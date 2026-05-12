# -*- coding: utf-8 -*-
"""
微信 PC 端：小程序入口 → 灵当 CRM →（分支）已见登录页则直接登录；
否则 设置 → 退出登录 →（若有）确认退出 → 再登录 →（可选）签到。

业务步骤集中在本服务类，便于维护与扩展。
"""

from __future__ import annotations

import logging
import csv
import subprocess
import time
import ctypes
import os
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pyautogui
import pyperclip

from services.image_matcher import (
    center_of_rect,
    match_template_multiscale,
    rect_from_match,
    screenshot_bgr,
)
from services.log_context import reset_log_account, set_log_account

logger = logging.getLogger(__name__)


class WeChatAutomationService:
    """根据配置文件与模板图执行自动化点击与登录。"""

    def __init__(self, config: Dict[str, Any]) -> None:
        self._cfg = config
        assets = Path(config.get("assets_dir", ".")).resolve()
        self._assets = assets
        self._step_delay = float(config.get("step_delay_sec", 1.0))
        self._threshold = float(config.get("match_threshold", 0.78))
        self._scales: List[float] = list(config.get("match_scales", [1.0]))
        self._templates: Dict[str, str] = dict(config.get("templates", {}))
        cred = dict(config.get("credentials", {}))
        # 旧：仅支持 credentials.enterprise_id/account/password
        self._enterprise = str(cred.get("enterprise_id", "")).strip()
        self._account = str(cred.get("account", "")).strip()
        self._password = str(cred.get("password", "")).strip()
        # 新：兼容 credentials.accounts 多账号配置；未传运行时凭据时默认取第一个账号
        if not (self._enterprise and self._account and self._password):
            accounts = cred.get("accounts")
            if isinstance(accounts, list) and accounts:
                first = dict(accounts[0] or {})
                self._enterprise = str(first.get("enterprise_id", "")).strip()
                self._account = str(first.get("account", "")).strip()
                self._password = str(first.get("password", "")).strip()
        self._current_task_label = ""
        lc = dict(config.get("login_clicks", {}))
        # 旧：整张「登陆界面」大图时，用相对匹配矩形比例点击（0~1）
        self._login_clicks = {
            "enterprise_field": tuple(lc.get("enterprise_field", [0.5, 0.38])),
            "account_field": tuple(lc.get("account_field", [0.5, 0.48])),
            "password_field": tuple(lc.get("password_field", [0.5, 0.58])),
            "login_button": tuple(lc.get("login_button", [0.3, 0.88])),
        }
        # 新：「登陆界面简版」只匹配顶部条带时，用匹配框底边中点 + 像素偏移点击下方表单
        # login_click_layout: relative_rect | below_match_bottom_center
        self._login_click_layout = str(
            config.get("login_click_layout", "relative_rect")
        ).strip()
        lpx = dict(config.get("login_clicks_px", {}))
        self._login_clicks_px = {
            "enterprise_field": tuple(lpx.get("enterprise_field", [0, 95])),
            "account_field": tuple(lpx.get("account_field", [0, 148])),
            "password_field": tuple(lpx.get("password_field", [0, 201])),
            # 未配置 login_submit_button 模板时，仍用像素偏移点「登录」
            "login_button": tuple(lpx.get("login_button", [-100, 278])),
        }
        # 若 templates 中配置了 login_submit_button 且文件存在，填表后改为匹配点击该图（如 登陆按钮.png）
        self._use_login_submit_image = False
        _lsb = self._templates.get("login_submit_button")
        if _lsb:
            _p = self._assets / str(_lsb)
            if _p.is_file():
                self._use_login_submit_image = True
            else:
                logger.warning(
                    "已配置 login_submit_button=%s 但文件不存在: %s，将回退为坐标点击。",
                    _lsb,
                    _p,
                )
        # 进入小程序后如何判断「当前是否是登录页」
        det = dict(config.get("login_detection", {}))
        self._after_crm_wait_sec = float(det.get("after_crm_wait_sec", 1.5))
        self._probe_retries = int(det.get("probe_retries", 8))
        self._probe_interval_sec = float(det.get("probe_interval_sec", 0.5))
        self._after_logout_wait_sec = float(det.get("after_logout_wait_sec", 2.0))
        self._post_logout_retries = int(det.get("post_logout_retries", 18))
        # 登录填表：tab_sequence=仅 Tab+粘贴（推荐）；tab_from_first=先点第一格再 Tab；click_each=三格各点一次
        self._login_fill_mode = str(config.get("login_fill_mode", "tab_sequence")).strip()
        self._login_field_focus_wait_sec = float(config.get("login_field_focus_wait_sec", 0.4))
        self._login_field_double_click = bool(config.get("login_field_double_click", True))
        self._login_tab_delay_sec = float(config.get("login_tab_delay_sec", 0.15))
        # 登录后页面动作：最近 -> 拜访签到 -> 请选择 -> 指定公司
        post = dict(config.get("post_login_flow", {}))
        self._post_login_enabled = bool(post.get("enabled", False))
        self._post_login_delay_sec = float(post.get("step_delay_sec", self._step_delay))
        launch = dict(config.get("wechat_launch", {}))
        self._wechat_process_name = str(
            launch.get("process_name", "WeChat.exe")
        ).strip() or "WeChat.exe"
        self._wechat_after_launch_wait_sec = float(launch.get("after_launch_wait_sec", 5.0))
        self._wechat_enter_retry = int(launch.get("enter_retry", 15))
        self._wechat_enter_interval_sec = float(launch.get("enter_interval_sec", 0.7))
        self._wechat_activate_attempts = int(launch.get("activate_attempts", 3))
        self._wechat_activate_wait_sec = float(launch.get("activate_wait_sec", 0.8))
        # 旧：进程已存在时只靠窗口句柄/Alt+Tab 抢前台。
        # 新：支持自定义快捷键唤起微信（如 ctrl+alt+w），更贴合个人习惯。
        self._wechat_bring_to_front_hotkey = str(
            launch.get("bring_to_front_hotkey", "")
        ).strip()
        self._wechat_bring_to_front_wait_sec = float(
            launch.get("bring_to_front_wait_sec", 1.0)
        )
        # 白屏自愈：激活后若截图几乎全白，则自动重启微信再继续流程
        self._wechat_white_screen_recover_enabled = bool(
            launch.get("white_screen_recover_enabled", True)
        )
        self._wechat_white_screen_mean_threshold = float(
            launch.get("white_screen_mean_threshold", 246.0)
        )
        self._wechat_white_screen_recover_wait_sec = float(
            launch.get("white_screen_recover_wait_sec", 2.2)
        )
        self._wechat_exe_candidates: List[str] = list(
            launch.get(
                "exe_candidates",
                [
                    r"C:\Program Files (x86)\Tencent\WeChat\WeChat.exe",
                    r"C:\Program Files\Tencent\WeChat\WeChat.exe",
                ],
            )
        )
        # 兼容：未配置 templates.enter_wechat 时，默认使用同目录「进入微信.png」
        # 旧：要求调用前手动打开微信并扫码登录。
        if "enter_wechat" not in self._templates:
            self._templates["enter_wechat"] = "进入微信.png"
        # 「确认微信登录」弹窗探测参数
        # 旧：点击登陆按钮后没有任何弹窗处理，遇到首次登录拦截会一直停在登录页。
        # 新：点击后短时间探测弹窗；命中则点击「确认」继续，未命中静默跳过。
        wlc = dict(config.get("wechat_login_confirm", {}))
        self._wlc_retries = int(wlc.get("retries", 6))
        self._wlc_retry_interval_sec = float(wlc.get("retry_interval_sec", 0.5))
        self._wlc_after_click_wait_sec = float(wlc.get("after_click_wait_sec", 1.5))

        cleanup = dict(config.get("post_cleanup", {}))
        self._post_cleanup_enabled = bool(cleanup.get("enabled", True))
        self._post_cleanup_process_names: List[str] = list(
            cleanup.get("process_names", ["WeChatAppEx.exe"])
        )
        self._failure_screenshot_dir = Path(
            str(config.get("failure_screenshot_dir", "failure_screenshots"))
        ).resolve()
        self._failure_capture_wait_sec = float(config.get("failure_capture_wait_sec", 1.2))
        self._failure_note_wait_sec = float(config.get("failure_note_wait_sec", 0.8))

    def _template_path(self, key: str) -> Path:
        name = self._templates.get(key)
        if not name:
            raise KeyError(f"配置 templates 缺少键: {key}")
        p = self._assets / name
        if not p.is_file():
            raise FileNotFoundError(f"模板不存在: {p}")
        return p

    def _sleep_step(self) -> None:
        time.sleep(self._step_delay)

    def _find_and_click(
        self,
        template_key: str,
        *,
        retries: int = 12,
        retry_interval_sec: float = 0.6,
    ) -> Tuple[int, int]:
        """在屏幕上查找模板并单击其中心；失败则重试若干次。"""
        path = self._template_path(template_key)
        last_score: Optional[float] = None
        for attempt in range(retries):
            screen = screenshot_bgr()
            match = match_template_multiscale(
                screen, path, self._threshold, self._scales
            )
            if match is not None:
                last_score = match[4]
                x, y = center_of_rect(rect_from_match(match))
                logger.info(
                    "匹配成功 key=%s file=%s center=(%s,%s) score=%.3f",
                    template_key,
                    path.name,
                    x,
                    y,
                    last_score,
                )
                pyautogui.click(x, y)
                return x, y
            logger.warning(
                "未找到模板 key=%s attempt=%s/%s",
                template_key,
                attempt + 1,
                retries,
            )
            time.sleep(retry_interval_sec)
        raise RuntimeError(
            f"多次重试后仍未找到模板: {template_key} ({path.name}), "
            f"最后得分={last_score}。请检查微信是否在前台、缩放/DPI、或适当降低 match_threshold。"
        )

    def _wait_for_template(
        self,
        template_key: str,
        *,
        retries: int = 15,
        retry_interval_sec: float = 0.6,
    ) -> bool:
        """等待模板出现（不点击），用于状态确认。"""
        path = self._template_path(template_key)
        for attempt in range(retries):
            screen = screenshot_bgr()
            match = match_template_multiscale(screen, path, self._threshold, self._scales)
            if match is not None:
                logger.info(
                    "状态匹配成功 key=%s file=%s score=%.3f",
                    template_key,
                    path.name,
                    match[4],
                )
                return True
            logger.warning(
                "等待状态未命中 key=%s attempt=%s/%s",
                template_key,
                attempt + 1,
                retries,
            )
            time.sleep(retry_interval_sec)
        return False

    @staticmethod
    def _sanitize_cmd_echo_text(text: str) -> str:
        sanitized = text
        for ch in ("&", "|", ">", "<", "^"):
            sanitized = sanitized.replace(ch, " ")
        sanitized = sanitized.replace("%", "%%")
        return sanitized

    def _notify_sign_failure(self, message: str) -> None:
        """
        失败时调用 note（这里使用 notepad 打开 sign.txt）。
        """
        safe_msg = self._sanitize_cmd_echo_text(message)
        cmd = f"echo {safe_msg} >> sign.txt && notepad sign.txt"
        subprocess.Popen(["cmd", "/c", cmd], shell=False)

    @staticmethod
    def _sanitize_filename(value: str) -> str:
        safe = value.strip()
        if not safe:
            return "unknown"
        for ch in ('\\', '/', ':', '*', '?', '"', '<', '>', '|', ' '):
            safe = safe.replace(ch, "_")
        return safe

    def capture_failure_screenshot_and_note(
        self,
        *,
        account_label: str,
        task_label: str,
        reason: str,
    ) -> None:
        """
        终态失败处理：
        1) 截图保存到本地目录（账号 + 失败时间命名）
        2) 调用 note（notepad）记录失败信息
        """
        failed_at = datetime.now()
        ts_text = failed_at.strftime("%Y%m%d_%H%M%S")
        account_text = self._sanitize_filename(account_label)
        file_name = f"{account_text}_{ts_text}.png"
        self._failure_screenshot_dir.mkdir(parents=True, exist_ok=True)
        output_path = self._failure_screenshot_dir / file_name
        # 旧逻辑：失败后立即截图并马上 note，极端情况下会抢焦点导致关键画面漏截。
        # 新逻辑：先等待画面稳定，再截图落盘，最后延时后再调用 note。
        if self._failure_capture_wait_sec > 0:
            time.sleep(self._failure_capture_wait_sec)
        try:
            screenshot_img = pyautogui.screenshot()
            screenshot_img.save(str(output_path))
            if not output_path.is_file():
                raise RuntimeError(f"截图文件未生成: {output_path}")
            logger.error(
                "重试后仍失败，已保存截图: task=%s account=%s file=%s reason=%s",
                task_label,
                account_label,
                output_path,
                reason,
            )
        except Exception as ex:
            logger.error(
                "重试后仍失败，截图保存失败: task=%s account=%s reason=%s screenshot_error=%s",
                task_label,
                account_label,
                reason,
                ex,
            )
        fail_msg = (
            f"签到最终失败 task={task_label} account={account_label} "
            f"time={failed_at.strftime('%Y-%m-%d %H:%M:%S')} screenshot={output_path} reason={reason}"
        )
        if self._failure_note_wait_sec > 0:
            time.sleep(self._failure_note_wait_sec)
        self._notify_sign_failure(fail_msg)

    def _find_and_click_any(
        self,
        template_keys: List[str],
        *,
        retries: int = 6,
        retry_interval_sec: float = 0.5,
    ) -> str:
        """按顺序尝试多个模板键，任意命中即点击并返回命中的键名。"""
        last_error: Optional[Exception] = None
        for key in template_keys:
            try:
                self._find_and_click(
                    key,
                    retries=retries,
                    retry_interval_sec=retry_interval_sec,
                )
                logger.info("多模板命中 key=%s", key)
                return key
            except (KeyError, FileNotFoundError) as ex:
                last_error = ex
                logger.debug("跳过不可用模板 key=%s error=%s", key, ex)
            except RuntimeError as ex:
                last_error = ex
                logger.warning("模板未命中 key=%s，继续尝试下一候选。", key)
        raise RuntimeError(f"候选模板均未命中: {template_keys}; last_error={last_error}")

    def _find_and_click_with_scroll_down(
        self,
        template_key: str,
        *,
        retries_per_round: int = 4,
        retry_interval_sec: float = 0.5,
        scroll_rounds: int = 4,
        scroll_pixels: int = -500,
        after_scroll_wait_sec: float = 0.35,
    ) -> Tuple[int, int]:
        """
        点击模板（带向下滚动兜底）：
        单轮未命中则向下滚动后继续匹配，直到滚动轮次耗尽。
        """
        # 旧：元素未命中时仅原地重试，列表项在可视区域外会持续失败。
        # 新：每轮匹配失败后自动向下滚动，再继续匹配，提升长页面命中率。
        last_error: Optional[Exception] = None
        total_rounds = max(1, int(scroll_rounds) + 1)
        for round_idx in range(total_rounds):
            try:
                return self._find_and_click(
                    template_key,
                    retries=max(1, int(retries_per_round)),
                    retry_interval_sec=retry_interval_sec,
                )
            except RuntimeError as ex:
                last_error = ex
                if round_idx >= total_rounds - 1:
                    break
                pyautogui.scroll(int(scroll_pixels))
                logger.warning(
                    "模板未命中，执行向下滚动后重试 key=%s round=%s/%s scroll=%s",
                    template_key,
                    round_idx + 1,
                    total_rounds - 1,
                    scroll_pixels,
                )
                time.sleep(after_scroll_wait_sec)
        raise RuntimeError(
            f"滚动重试后仍未找到模板: {template_key}; last_error={last_error}"
        )

    def _click_relative_to_rect(
        self,
        rect: Tuple[int, int, int, int],
        rel_xy: Tuple[float, float],
        *,
        clicks: int = 1,
    ) -> None:
        x0, y0, w, h = rect
        rx, ry = rel_xy
        cx = int(x0 + w * rx)
        cy = int(y0 + h * ry)
        pyautogui.click(cx, cy, clicks=clicks, interval=0.07)
        logger.info("相对点击 rect=%s rel=%s -> (%s,%s) clicks=%s", rect, rel_xy, cx, cy, clicks)

    def _click_below_match_bottom_center(
        self,
        rect: Tuple[int, int, int, int],
        dxy: Tuple[int, int],
        *,
        clicks: int = 1,
    ) -> None:
        """以匹配矩形底边中点为锚点，加像素偏移 (dx, dy) 点击（dy 向下为正）。"""
        x0, y0, w, h = rect
        ax = x0 + w // 2
        ay = y0 + h
        dx, dy = int(dxy[0]), int(dxy[1])
        cx, cy = ax + dx, ay + dy
        pyautogui.click(cx, cy, clicks=clicks, interval=0.07)
        logger.info(
            "底边锚点点击 rect=%s anchor=(%s,%s) offset=%s -> (%s,%s) clicks=%s",
            rect,
            ax,
            ay,
            dxy,
            cx,
            cy,
            clicks,
        )

    def _clear_focused_input(self) -> None:
        """
        清空当前焦点输入框的已有内容。
        # 旧：依赖 _paste_text 内部的 Ctrl+A + Ctrl+V 实现“全选并覆盖”，
        #     在 Electron/webview 输入框上 Ctrl+A 可能不生效，导致粘贴变成追加。
        # 新：两路兜底——先 Ctrl+A + Delete，再 End + Shift+Home + Delete 行清空。
        """
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.05)
        pyautogui.press("delete")
        time.sleep(0.05)
        pyautogui.press("end")
        time.sleep(0.03)
        pyautogui.hotkey("shift", "home")
        time.sleep(0.03)
        pyautogui.press("delete")
        time.sleep(0.05)

    def _paste_text(self, text: str) -> None:
        """通过剪贴板粘贴，支持中文。

        # 旧：仅 Ctrl+A + Ctrl+V，遇到 Ctrl+A 不生效的输入框会变成追加。
        # 新：先显式清空已有内容，再粘贴，避免在“账号/密码/企业号”里出现残留拼接。
        """
        pyperclip.copy(text)
        time.sleep(0.05)
        self._clear_focused_input()
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.12)

    def _snapshot_login_match(self) -> Optional[Tuple[int, int, int, int, float]]:
        """当前屏幕是否出现登录页模板（单次截图）。"""
        login_tpl = self._template_path("login_screen")
        screen = screenshot_bgr()
        return match_template_multiscale(screen, login_tpl, self._threshold, self._scales)

    def _is_process_running(self, image_name: str) -> bool:
        """Windows 下通过 tasklist 判断指定进程是否存在。"""
        proc = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image_name}"],
            capture_output=True,
            text=True,
            encoding="gbk",
            errors="ignore",
            check=False,
        )
        output = f"{proc.stdout}\n{proc.stderr}".lower()
        return image_name.lower() in output

    def _list_process_ids(self, image_name: str) -> List[int]:
        """列出指定进程名的 PID（Windows tasklist /FO CSV）。"""
        proc = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="gbk",
            errors="ignore",
            check=False,
        )
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        pids: List[int] = []
        for line in lines:
            # 未命中时会返回提示文本而非 CSV
            if line.lower().startswith("info:"):
                continue
            try:
                row = next(csv.reader([line]))
                if len(row) >= 2:
                    pids.append(int(row[1]))
            except Exception:
                continue
        return pids

    def _activate_wechat_window(self) -> bool:
        """
        尝试拉起微信主窗口到前台。
        优先按类名 FindWindow（稳定），次选按 PID 枚举（含不可见窗口，覆盖托盘状态）。
        """
        if os.name != "nt":
            return False

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        SW_RESTORE = 9

        # --- 策略1：按已知微信主窗口类名直接定位（最稳，含托盘/最小化状态）---
        # 旧版微信类名为 "WeChat"，新版微信（Weixin.exe）为 "WeChatMainWndForPC"
        hwnd = 0
        for class_name in ("WeChatMainWndForPC", "WeChat"):
            h = user32.FindWindowW(class_name, None)
            if h:
                hwnd = int(h)
                logger.info("通过窗口类名找到微信窗口 class=%s hwnd=%s", class_name, hwnd)
                break

        # --- 策略2：按 PID 枚举（含不可见窗口，覆盖微信收到托盘的情况）---
        # 旧：只枚举 IsWindowVisible=True 的窗口，托盘状态下主窗口不可见导致枚举为空
        if not hwnd:
            pids = self._list_process_ids(self._wechat_process_name)
            if not pids:
                logger.warning("_activate_wechat_window: 未找到微信进程 PID，激活失败。")
                return False

            windows: List[int] = []
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

            def _enum_callback(h: int, _lp: int) -> bool:
                pid = ctypes.c_ulong(0)
                user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if int(pid.value) in pids:
                    # 新：不再过滤 IsWindowVisible，托盘/隐藏窗口也纳入
                    windows.append(int(h))
                return True

            user32.EnumWindows(WNDENUMPROC(_enum_callback), 0)
            if not windows:
                logger.warning("_activate_wechat_window: PID=%s 下未找到任何窗口，激活失败。", pids)
                return False
            hwnd = windows[0]
            logger.info("通过 PID 枚举找到微信窗口 hwnd=%s (共 %s 个)", hwnd, len(windows))

        # --- 拉前台 ---
        try:
            user32.AllowSetForegroundWindow(0xFFFFFFFF)
        except Exception:
            pass

        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)
        cur_tid = kernel32.GetCurrentThreadId()
        attached_fg = False
        attached_target = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if target_tid and target_tid != cur_tid:
                attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
            time.sleep(0.3)
            success = int(user32.GetForegroundWindow()) == int(hwnd)
            if success:
                logger.info("已通过窗口句柄激活微信前台 hwnd=%s", hwnd)
            else:
                logger.warning("SetForegroundWindow 调用完成但前台窗口不符 hwnd=%s fg=%s", hwnd, user32.GetForegroundWindow())
            return success
        finally:
            if attached_target:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)

    def _launch_wechat_if_needed(self) -> bool:
        """
        确保微信进程存在。
        返回 True 表示本次新拉起了微信，False 表示已在运行。
        """
        if self._is_process_running(self._wechat_process_name):
            logger.info("检测到微信进程已在运行：%s", self._wechat_process_name)
            self._bring_wechat_to_front_by_hotkey_if_configured()
            return False

        logger.info("未检测到微信进程，准备自动启动微信。")
        last_error: Optional[Exception] = None
        for candidate in self._wechat_exe_candidates:
            p = Path(candidate)
            if not p.is_file():
                logger.debug("跳过不存在的微信路径: %s", p)
                continue
            try:
                subprocess.Popen([str(p)], shell=False)
                logger.info("已启动微信: %s", p)
                time.sleep(self._wechat_after_launch_wait_sec)
                return True
            except Exception as ex:
                last_error = ex
                logger.warning("启动微信失败 path=%s error=%s", p, ex)

        raise RuntimeError(
            "未检测到微信且自动启动失败。"
            "请检查 WeChat.exe 安装路径，或在 config.yaml 的 wechat_launch.exe_candidates 中补充路径。"
            + (f" 最后错误: {last_error}" if last_error else "")
        )

    def _bring_wechat_to_front_by_hotkey_if_configured(self) -> None:
        """
        如果配置了快捷键，则发送组合键唤起微信窗口。
        例如：ctrl+alt+w
        """
        hotkey_text = self._wechat_bring_to_front_hotkey
        if not hotkey_text:
            return
        keys = [k.strip().lower() for k in hotkey_text.split("+") if k.strip()]
        if not keys:
            return
        try:
            pyautogui.hotkey(*keys)
            logger.info("已发送微信唤起快捷键: %s", hotkey_text)
            time.sleep(self._wechat_bring_to_front_wait_sec)
        except Exception as ex:
            logger.warning("发送微信唤起快捷键失败 hotkey=%s error=%s", hotkey_text, ex)

    def _is_white_screen_now(self) -> bool:
        """
        判断当前屏幕是否近似白屏（激活后短时间使用）。
        说明：白屏时整屏平均亮度通常非常高，且模板持续无法命中。
        """
        screen = screenshot_bgr()
        mean_value = float(screen.mean())
        is_white = mean_value >= self._wechat_white_screen_mean_threshold
        logger.info(
            "白屏检测 mean=%.2f threshold=%.2f is_white=%s",
            mean_value,
            self._wechat_white_screen_mean_threshold,
            is_white,
        )
        return is_white

    def _restart_wechat_for_white_screen(self) -> None:
        """
        白屏恢复：结束微信相关进程后重启。
        """
        # 旧：仅报“未到前台”，不会自愈白屏。
        # 新：白屏时先清理进程，再重新拉起微信。
        kill_names: List[str] = []
        for name in [self._wechat_process_name, "WeChatAppEx.exe"]:
            n = str(name).strip()
            if n and n not in kill_names:
                kill_names.append(n)
        for proc_name in kill_names:
            subprocess.run(
                ["taskkill", "/F", "/T", "/IM", proc_name],
                capture_output=True,
                text=True,
                encoding="gbk",
                errors="ignore",
                check=False,
            )
        time.sleep(1.0)
        self._launch_wechat_if_needed()
        time.sleep(self._wechat_white_screen_recover_wait_sec)

    def _ensure_wechat_and_enter(self) -> None:
        """
        启动阶段：
        1) 检查微信进程，不在则启动；
        2) 点击「进入微信」按钮（模板 key: enter_wechat）。
        """
        launched = self._launch_wechat_if_needed()

        # 进程已在运行时，可能窗口仍在后台，先检查当前是否已可见。
        if self._snapshot_login_match() is not None:
            logger.info("已检测到登录页，无需点击 enter_wechat。")
            return
        try:
            self._find_and_click("mini_program_button", retries=1, retry_interval_sec=0.01)
            logger.info("已检测到微信主界面，无需点击 enter_wechat。")
            return
        except Exception:
            pass

        # 仅在新启动微信时强依赖「进入微信」按钮。
        if launched:
            try:
                self._find_and_click(
                    "enter_wechat",
                    retries=self._wechat_enter_retry,
                    retry_interval_sec=self._wechat_enter_interval_sec,
                )
                self._sleep_step()
                return
            except Exception as ex:
                logger.warning("点击 enter_wechat 失败，准备前台激活兜底: %s", ex)

        # 兜底：先用窗口句柄强激活，失败再 Alt+Tab。
        for i in range(self._wechat_activate_attempts):
            activated = self._activate_wechat_window()
            if not activated:
                pyautogui.hotkey("alt", "tab")
            time.sleep(self._wechat_activate_wait_sec)
            if (
                self._wechat_white_screen_recover_enabled
                and i == 0
                and self._is_white_screen_now()
            ):
                logger.warning("检测到微信白屏，执行自动重启恢复。")
                self._restart_wechat_for_white_screen()
                try:
                    self._find_and_click(
                        "enter_wechat",
                        retries=self._wechat_enter_retry,
                        retry_interval_sec=self._wechat_enter_interval_sec,
                    )
                    self._sleep_step()
                except Exception as ex:
                    logger.warning("白屏恢复后点击 enter_wechat 失败: %s", ex)
            if self._snapshot_login_match() is not None:
                logger.info("前台激活后检测到登录页。")
                return
            try:
                self._find_and_click("mini_program_button", retries=1, retry_interval_sec=0.01)
                logger.info("前台激活后检测到微信主界面。")
                return
            except Exception:
                logger.warning(
                    "前台激活尝试 %s/%s 仍未检测到微信界面。",
                    i + 1,
                    self._wechat_activate_attempts,
                )

        raise RuntimeError("微信进程已运行但界面未到前台。请先手动把微信切到前台后重试。")

    def _wait_for_login_screen(
        self,
        *,
        retries: int,
        interval_sec: float,
        phase: str,
    ) -> Optional[Tuple[int, int, int, int, float]]:
        """在若干次尝试内等待登录页出现；找到则返回匹配五元组，否则 None。"""
        for attempt in range(retries):
            m = self._snapshot_login_match()
            if m is not None:
                logger.info(
                    "%s：检测到登录界面 score=%.3f rect=%s (attempt %s/%s)",
                    phase,
                    m[4],
                    rect_from_match(m),
                    attempt + 1,
                    retries,
                )
                return m
            logger.debug(
                "%s：尚未匹配到登录页 attempt=%s/%s",
                phase,
                attempt + 1,
                retries,
            )
            time.sleep(interval_sec)
        return None

    def _dismiss_wechat_login_confirm_if_present(self) -> bool:
        """
        点击登陆按钮后，部分账号/设备会弹出「在该电脑上使用微信登录」二次确认弹窗。
        若在短时间内出现则点击「确认」；未出现则静默跳过，不抛异常。

        返回值：True 表示命中并点击，False 表示未出现。

        # 旧逻辑：点击登陆按钮 -> sleep -> 直接进入 post_login_flow，
        # 遇到弹窗时会被遮挡，导致后续模板（最近/拜访签到）一直匹配不到。
        # 新逻辑：在 _fill_login_form 末尾增加一次轻量级探测，命中即点击放行。
        """
        key = "wechat_login_confirm"
        name = self._templates.get(key)
        if not name:
            logger.debug("未配置 templates.%s，跳过「确认微信登录」探测。", key)
            return False
        path = self._assets / str(name)
        if not path.is_file():
            logger.warning(
                "模板文件不存在: %s，跳过「确认微信登录」探测。", path
            )
            return False

        for attempt in range(self._wlc_retries):
            screen = screenshot_bgr()
            match = match_template_multiscale(
                screen, path, self._threshold, self._scales
            )
            if match is not None:
                x, y = center_of_rect(rect_from_match(match))
                logger.info(
                    "检测到「确认微信登录」弹窗 score=%.3f -> 点击确认 (%s,%s) (attempt %s/%s)",
                    match[4],
                    x,
                    y,
                    attempt + 1,
                    self._wlc_retries,
                )
                pyautogui.click(x, y)
                if self._wlc_after_click_wait_sec > 0:
                    time.sleep(self._wlc_after_click_wait_sec)
                return True
            logger.debug(
                "未匹配到「确认微信登录」弹窗 attempt=%s/%s",
                attempt + 1,
                self._wlc_retries,
            )
            time.sleep(self._wlc_retry_interval_sec)

        logger.info("未检测到「确认微信登录」弹窗，按原流程继续。")
        return False

    def _fill_login_form(self, rect: Tuple[int, int, int, int]) -> None:
        """根据 login_click_layout / login_fill_mode 填表；顺序固定为 企业号 → 账号 → 密码。"""
        logger.info(
            "开始填写登录表单 rect=%s layout=%s fill_mode=%s",
            rect,
            self._login_click_layout,
            self._login_fill_mode,
        )
        if not (self._enterprise and self._account and self._password):
            raise ValueError("请在 config.yaml 的 credentials 中填写 enterprise_id、account、password。")

        if self._login_click_layout == "below_match_bottom_center":
            click_fn = self._click_below_match_bottom_center
            keys_px = self._login_clicks_px
        else:
            # 旧布局：整张登录图模板，点击位置为相对匹配矩形比例
            click_fn = self._click_relative_to_rect
            keys_px = self._login_clicks

        clicks = 2 if self._login_field_double_click else 1

        if self._login_fill_mode == "tab_sequence":
            # 简化：不点输入框坐标。检测到登录页后：Tab → 企业号 → Tab → 账号 → Tab → 密码
            # 旧：tab_from_first / click_each 依赖像素或首格点击，易因 DPI/缩放错位
            pyautogui.press("tab")
            time.sleep(self._login_tab_delay_sec)
            self._paste_text(self._enterprise)
            self._sleep_step()

            pyautogui.press("tab")
            time.sleep(self._login_tab_delay_sec)
            self._paste_text(self._account)
            self._sleep_step()

            pyautogui.press("tab")
            time.sleep(self._login_tab_delay_sec)
            self._paste_text(self._password)
            self._sleep_step()
        elif self._login_fill_mode == "tab_from_first":
            # 只点第一格（企业号），用 Tab 切到第二、第三格，减少纵向坐标误差
            # 旧：三格分别 click_each 各点一次，容易点偏导致企业号没落进第一框
            if self._login_click_layout == "below_match_bottom_center":
                self._click_below_match_bottom_center(
                    rect, keys_px["enterprise_field"], clicks=clicks
                )
            else:
                self._click_relative_to_rect(
                    rect, keys_px["enterprise_field"], clicks=clicks
                )
            time.sleep(self._login_field_focus_wait_sec)
            self._paste_text(self._enterprise)
            self._sleep_step()

            pyautogui.press("tab")
            time.sleep(self._login_tab_delay_sec)
            self._paste_text(self._account)
            self._sleep_step()

            pyautogui.press("tab")
            time.sleep(self._login_tab_delay_sec)
            self._paste_text(self._password)
            self._sleep_step()
        else:
            # click_each：三格分别点击再粘贴
            click_fn(rect, keys_px["enterprise_field"], clicks=clicks)
            time.sleep(self._login_field_focus_wait_sec)
            self._paste_text(self._enterprise)
            self._sleep_step()

            click_fn(rect, keys_px["account_field"], clicks=clicks)
            time.sleep(self._login_field_focus_wait_sec)
            self._paste_text(self._account)
            self._sleep_step()

            click_fn(rect, keys_px["password_field"], clicks=clicks)
            time.sleep(self._login_field_focus_wait_sec)
            self._paste_text(self._password)
            self._sleep_step()

        # 旧：click_fn(rect, keys_px["login_button"])  # 用坐标点「登录」
        if self._use_login_submit_image:
            self._find_and_click("login_submit_button")
        else:
            click_fn(rect, keys_px["login_button"], clicks=1)
        logger.info("已触发登录（图像或坐标），等待页面跳转。")
        self._sleep_step()

        # 旧：点击「登录」后直接返回，遇到首次登录会被「确认微信登录」弹窗挡住。
        # 新：在此处轻量探测一次，命中则点掉确认按钮，未命中静默跳过。
        self._dismiss_wechat_login_confirm_if_present()

    def _apply_runtime_credentials(self, credentials: Optional[Dict[str, str]]) -> Tuple[str, str, str]:
        """
        临时覆盖本次执行所用登录凭证，执行完成后由调用方恢复。
        """
        old_enterprise, old_account, old_password = (
            self._enterprise,
            self._account,
            self._password,
        )
        if credentials:
            self._enterprise = str(credentials.get("enterprise_id", "")).strip()
            self._account = str(credentials.get("account", "")).strip()
            self._password = str(credentials.get("password", "")).strip()
        return old_enterprise, old_account, old_password

    def run_prepare_and_login(self) -> None:
        """
        步骤 2~5：小程序按钮 → 灵当 CRM →
        若已是登录界面则直接登录；否则 设置 → 退出登录 → 确认退出 → 再登录。

        步骤 1（打开微信并扫码登录）须由用户手动完成。

        # 旧逻辑（始终先退出再登录，已废弃）：
        # 小程序 → CRM → 设置 → 退出 → 匹配登录页 → 填表
        """
        # 2. 小程序入口
        self._find_and_click("mini_program_button")
        self._sleep_step()

        # 3. 灵当 CRM
        self._find_and_click("lingdang_crm")
        self._sleep_step()
        time.sleep(self._after_crm_wait_sec)

        # 4a. 会话仍有效时，小程序可能直接停在登录页（例如上次未登进）
        login_match = self._wait_for_login_screen(
            retries=self._probe_retries,
            interval_sec=self._probe_interval_sec,
            phase="进入小程序后",
        )
        if login_match is not None:
            logger.info("当前为登录界面，跳过「设置 → 退出登录」。")
            self._fill_login_form(rect_from_match(login_match))
            return

        # 4b. 已登录业务页：先退出再登录
        logger.info("未检测到登录界面，判定为已登录状态，执行设置 → 退出登录。")
        self._find_and_click("settings")
        self._sleep_step()
        self._find_and_click("logout")
        self._sleep_step()
        # 旧：仅点击「退出登陆」即认为已退出（部分版本会弹二次确认）
        # 新：若配置了 templates.logout_confirm（如 确认退出.png），再点一次才真正退出
        _logout_confirm = str(self._templates.get("logout_confirm") or "").strip()
        if _logout_confirm:
            self._find_and_click("logout_confirm")
            self._sleep_step()
        else:
            logger.info("未配置 templates.logout_confirm，跳过「确认退出」步骤。")
        time.sleep(max(self._after_logout_wait_sec, self._step_delay))

        login_match = self._wait_for_login_screen(
            retries=self._post_logout_retries,
            interval_sec=self._probe_interval_sec,
            phase="退出登录后",
        )
        if login_match is None:
            raise RuntimeError(
                "退出登录后仍未匹配到登录页模板（如「登陆界面简版.png」）。"
                "可调低 match_threshold，或增大 login_detection.post_logout_retries / after_logout_wait_sec；"
                "若点击位置不准，请调 login_clicks_px。"
            )
        self._fill_login_form(rect_from_match(login_match))

    def run_sign_in_if_enabled(self) -> None:
        """兼容旧版签到流程（默认关闭）。"""
        si = dict(self._cfg.get("sign_in", {}))
        # 旧：sign_in.enabled 控制“签到页->确认按钮”流程。
        # 新：该字段用于定位签到主流程；旧流程改为 legacy_enabled 单独开关，避免重复执行。
        if not si.get("legacy_enabled", False):
            logger.info("sign_in.legacy_enabled 为 false，跳过旧版签到步骤。")
            return

        delay = float(si.get("step_delay_sec", self._step_delay))
        page_name = si.get("page_template")
        confirm_name = si.get("confirm_template")
        if not page_name or not confirm_name:
            raise ValueError("开启签到时请在 sign_in 中配置 page_template 与 confirm_template。")

        # 临时覆盖 templates 键名：使用独立文件名
        old = dict(self._templates)
        try:
            self._templates["sign_page"] = str(page_name)
            self._templates["sign_confirm"] = str(confirm_name)
            self._step_delay = delay
            self._find_and_click("sign_page")
            self._sleep_step()
            self._find_and_click("sign_confirm")
            self._sleep_step()
        finally:
            self._templates = old
            self._step_delay = float(self._cfg.get("step_delay_sec", 1.0))

    def run_location_sign_flow(self) -> None:
        """
        定位签到流程：
        点击定位 -> 等待计算误差 -> 点击签到 -> 等待签到成功。
        """
        si = dict(self._cfg.get("sign_in", {}))
        if not si.get("enabled", True):
            logger.info("sign_in.enabled 为 false，跳过定位签到流程。")
            return

        wait_retries = int(si.get("wait_retries", 25))
        wait_interval = float(si.get("wait_interval_sec", 0.8))
        task_label = self._current_task_label or self._account or "unknown"
        logger.info("开始执行定位签到 task=%s account=%s", task_label, self._account)
        try:
            # 旧：点击定位后直接继续，不校验定位状态，也不强制校验签到成功。
            # 新：严格按「计算误差 -> 签到 -> 签到成功」状态推进。
            self._find_and_click("click_location")
            self._sleep_step()
            if not self._wait_for_template(
                "calc_error",
                retries=wait_retries,
                retry_interval_sec=wait_interval,
            ):
                raise RuntimeError("点击定位后未出现「计算误差」状态")
            self._find_and_click("sign_button")
            self._sleep_step()
            if not self._wait_for_template(
                "sign_success",
                retries=wait_retries,
                retry_interval_sec=wait_interval,
            ):
                raise RuntimeError("流程结束前未匹配到「签到成功」")
            logger.info("签到成功 task=%s account=%s", task_label, self._account)
        except Exception as ex:
            fail_msg = f"签到失败 task={task_label} account={self._account} reason={ex}"
            logger.error(fail_msg)
            # 旧逻辑：首轮失败就立刻 note；会造成多次失败通知刷屏。
            # 新逻辑：由调度层在“唯一一次重试也失败”后统一截图并 note。
            raise

    def _is_off_work_task(self, task_label: str) -> bool:
        """
        判断当前任务是否为下班签退任务。
        """
        text = str(task_label or "").strip().lower()
        return text.startswith("off_work/") or text == "off_work" or "/off_work" in text

    def run_off_work_sign_out_flow(self) -> None:
        """
        下班签退流程（严格按模板顺序）：
        1) 拜访签到 -> 签到历史 -> 未签退 -> 签退
        2) 点击签退 -> 等待计算误差 -> 最终签退
        """
        si = dict(self._cfg.get("sign_in", {}))
        if not si.get("enabled", True):
            logger.info("sign_in.enabled 为 false，跳过下班签退流程。")
            return

        wait_retries = int(si.get("wait_retries", 25))
        wait_interval = float(si.get("wait_interval_sec", 0.8))
        task_label = self._current_task_label or self._account or "unknown"
        logger.info("开始执行下班签退 task=%s account=%s", task_label, self._account)
        try:
            # 旧：统一走上班签到流程，无法完成下班签退。
            # 新：下班任务严格按「拜访签到 -> 签到历史 -> 未签退 -> 签退」进入签退页。
            self._find_and_click("visit_sign_in")
            self._sleep_step()
            self._find_and_click_with_scroll_down("sign_history")
            self._sleep_step()
            self._find_and_click_with_scroll_down("unsigned_out")
            self._sleep_step()
            self._find_and_click_with_scroll_down("sign_out")
            self._sleep_step()

            # 旧：没有签退页内动作。
            # 新：进入签退页后执行「点击签退 -> 等待计算误差 -> 最终签退」。
            self._find_and_click_with_scroll_down("click_sign_out")
            self._sleep_step()
            if not self._wait_for_template(
                "calc_error",
                retries=wait_retries,
                retry_interval_sec=wait_interval,
            ):
                raise RuntimeError("点击签退后未出现「计算误差」状态")
            self._find_and_click_with_scroll_down("final_sign_out")
            self._sleep_step()
            logger.info("下班签退完成 task=%s account=%s", task_label, self._account)
        except Exception:
            raise

    def run_post_login_flow_if_enabled(self) -> None:
        """
        登录后固定动作（可选）：
        最近 -> 拜访签到 -> 请选择 -> 上海万昆科技发展有限公司珠海分 -> 点击定位。
        """
        if not self._post_login_enabled:
            logger.info("post_login_flow.enabled 为 false，跳过登录后固定动作。")
            return

        old_delay = self._step_delay
        self._step_delay = self._post_login_delay_sec
        try:
            # 旧：登录后直接结束（或仅走 sign_in 占位）
            # 新：先执行登录后固定页面动作
            self._find_and_click_any(
                ["recent", "recent_1", "recent_2"],
                retries=4,
                retry_interval_sec=0.4,
            )
            self._sleep_step()
            self._find_and_click("visit_sign_in")
            self._sleep_step()
            self._find_and_click("please_select")
            self._sleep_step()
            self._find_and_click("company_zhuhai")
            self._sleep_step()
            self.run_location_sign_flow()
        finally:
            self._step_delay = old_delay

    def run_post_cleanup_if_enabled(self) -> None:
        """流程结束后清理指定进程（默认 WeChatAppEx.exe）。"""
        if not self._post_cleanup_enabled:
            logger.info("post_cleanup.enabled 为 false，跳过进程清理。")
            return
        for name in self._post_cleanup_process_names:
            proc_name = str(name).strip()
            if not proc_name:
                continue
            if not self._is_process_running(proc_name):
                logger.info("清理跳过：进程未运行 %s", proc_name)
                continue
            cmd = ["taskkill", "/F", "/T", "/IM", proc_name]
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="gbk",
                errors="ignore",
                check=False,
            )
            if result.returncode == 0:
                logger.info("已结束进程: %s", proc_name)
            else:
                logger.warning(
                    "结束进程失败 name=%s code=%s output=%s",
                    proc_name,
                    result.returncode,
                    (result.stdout or result.stderr).strip(),
                )

    def run_full_flow(
        self,
        credentials: Optional[Dict[str, str]] = None,
        task_label: str = "",
    ) -> None:
        """登录前置 + 可选签到。"""
        old_enterprise, old_account, old_password = self._apply_runtime_credentials(credentials)
        old_task_label = self._current_task_label
        account_token = set_log_account(
            str(credentials.get("account", "")).strip() if credentials else self._account
        )
        self._current_task_label = task_label
        try:
            self._ensure_wechat_and_enter()
            self.run_prepare_and_login()
            is_off_work = self._is_off_work_task(self._current_task_label)
            if is_off_work:
                self.run_off_work_sign_out_flow()
            else:
                self.run_post_login_flow_if_enabled()
                self.run_sign_in_if_enabled()
            # 旧逻辑：仅成功路径才执行 post_cleanup，失败时可能残留微信进程影响其他账号/重试。
            # 新逻辑：清理移动到 finally，保证成功或失败都执行一次清理。
        except Exception:
            raise
        finally:
            try:
                self.run_post_cleanup_if_enabled()
            except Exception as cleanup_ex:
                # 清理失败不覆盖主流程异常，避免吞掉真实失败原因。
                logger.warning("流程结束后清理进程失败: %s", cleanup_ex)
            reset_log_account(account_token)
            self._enterprise, self._account, self._password = (
                old_enterprise,
                old_account,
                old_password,
            )
            self._current_task_label = old_task_label
