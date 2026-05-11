# -*- coding: utf-8 -*-
"""
签到调度服务：
1) 每天根据配置的时间范围，分别为上班/下班生成一个随机执行时间；
2) 常驻运行，到点触发一次完整签到流程；
3) 每个时段每天最多执行一次。
"""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time
import json
from typing import Dict, List
from urllib.error import URLError
from urllib.request import Request, urlopen

from services.wechat_automation_service import WeChatAutomationService

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TimeWindow:
    start: dt_time
    end: dt_time


@dataclass(frozen=True)
class PlannedTask:
    task_id: str
    slot: str
    account_label: str
    planned_time: datetime
    credentials: Dict[str, str]


class AttendanceSchedulerService:
    """根据上/下班时间范围，按日随机触发签到流程。"""

    def __init__(self, config: dict) -> None:
        self._cfg = config
        self._automation = WeChatAutomationService(config)
        schedule = dict(config.get("attendance_schedule", {}))
        self._enabled = bool(schedule.get("enabled", False))
        self._check_interval_sec = int(schedule.get("check_interval_sec", 30))
        self._idle_sleep_max_sec = int(schedule.get("idle_sleep_max_sec", 1800))
        self._holiday_api_url_template = str(
            schedule.get(
                "holiday_api_url_template",
                "https://timor.tech/api/holiday/info/{date}",
            )
        ).strip()
        self._holiday_api_timeout_sec = int(schedule.get("holiday_api_timeout_sec", 8))
        self._holiday_api_retry_count = int(schedule.get("holiday_api_retry_count", 2))
        self._holiday_api_fail_open = bool(schedule.get("holiday_api_fail_open", True))
        self._min_account_task_gap_sec = int(schedule.get("min_account_task_gap_sec", 120))
        self._work_window = self._parse_window(
            str(schedule.get("work_time_range", "08:30-08:50")), "work_time_range"
        )
        self._off_work_window = self._parse_window(
            str(schedule.get("off_work_time_range", "18:40-19:30")),
            "off_work_time_range",
        )
        self._accounts = self._load_accounts(config)

        self._planned_date: date | None = None
        self._planned_tasks: List[PlannedTask] = []
        self._executed_task_ids: set[str] = set()
        self._failed_first_pass_task_ids: set[str] = set()
        self._retry_completed_task_ids: set[str] = set()
        self._retry_queue: List[PlannedTask] = []

    @staticmethod
    def _load_accounts(config: dict) -> List[Dict[str, str]]:
        cred = dict(config.get("credentials", {}))
        accounts = cred.get("accounts")
        normalized: List[Dict[str, str]] = []
        if isinstance(accounts, list) and accounts:
            for idx, item in enumerate(accounts, start=1):
                row = dict(item or {})
                enterprise_id = str(row.get("enterprise_id", "")).strip()
                account = str(row.get("account", "")).strip()
                password = str(row.get("password", "")).strip()
                if not (enterprise_id and account and password):
                    raise ValueError(
                        f"credentials.accounts[{idx}] 必须包含 enterprise_id/account/password"
                    )
                normalized.append(
                    {
                        "enterprise_id": enterprise_id,
                        "account": account,
                        "password": password,
                    }
                )
            return normalized

        enterprise_id = str(cred.get("enterprise_id", "")).strip()
        account = str(cred.get("account", "")).strip()
        password = str(cred.get("password", "")).strip()
        if not (enterprise_id and account and password):
            raise ValueError("请在 credentials 中配置账号信息，或改为 credentials.accounts 列表。")
        normalized.append(
            {
                "enterprise_id": enterprise_id,
                "account": account,
                "password": password,
            }
        )
        return normalized

    @staticmethod
    def _parse_clock(value: str, field_name: str) -> dt_time:
        parts = value.strip().split(":")
        if len(parts) != 2:
            raise ValueError(f"{field_name} 时间格式错误: {value}，应为 HH:MM")
        hour = int(parts[0])
        minute = int(parts[1])
        if hour < 0 or hour > 23 or minute < 0 or minute > 59:
            raise ValueError(f"{field_name} 时间超出范围: {value}")
        return dt_time(hour=hour, minute=minute)

    @classmethod
    def _parse_window(cls, value: str, field_name: str) -> TimeWindow:
        # 兼容 "08:30-08:50" / "08:30 - 08:50" / "08:30~08:50"
        m = re.match(r"^\s*(\d{1,2}:\d{2})\s*[-~]\s*(\d{1,2}:\d{2})\s*$", value)
        if not m:
            raise ValueError(f"{field_name} 配置格式错误: {value}，应为 HH:MM-HH:MM")
        start = cls._parse_clock(m.group(1), field_name)
        end = cls._parse_clock(m.group(2), field_name)
        if (end.hour, end.minute) < (start.hour, start.minute):
            raise ValueError(f"{field_name} 结束时间不能早于开始时间: {value}")
        return TimeWindow(start=start, end=end)

    @staticmethod
    def _random_time_in_window(
        target_date: date,
        window: TimeWindow,
        *,
        not_before: datetime | None = None,
    ) -> datetime:
        start_dt = datetime.combine(target_date, window.start)
        end_dt = datetime.combine(target_date, window.end)
        # 旧：固定在整段窗口内随机；服务在窗口中途启动时可能立刻触发。
        # 新：若传入 not_before，则从 max(start_dt, not_before) 开始随机，避免“刚启动就补跑”。
        if not_before is not None and not_before > start_dt:
            start_dt = not_before
        start_ts = int(start_dt.timestamp())
        end_ts = int(end_dt.timestamp())
        if start_ts > end_ts:
            return end_dt
        chosen_ts = random.randint(start_ts, end_ts)
        return datetime.fromtimestamp(chosen_ts)

    @staticmethod
    def _random_times_in_window_with_gap(
        target_date: date,
        window: TimeWindow,
        count: int,
        min_gap_sec: int,
        *,
        not_before: datetime | None = None,
    ) -> List[datetime]:
        start_dt = datetime.combine(target_date, window.start)
        end_dt = datetime.combine(target_date, window.end)
        if not_before is not None and not_before > start_dt:
            start_dt = not_before

        start_ts = int(start_dt.timestamp())
        end_ts = int(end_dt.timestamp())
        if count <= 0:
            return []
        if start_ts > end_ts:
            raise ValueError("时间窗口已过，无法生成任务。")
        if min_gap_sec < 0:
            min_gap_sec = 0

        need_span = (count - 1) * min_gap_sec
        available_span = end_ts - start_ts
        if available_span < need_span:
            raise ValueError(
                f"时间窗口不足以容纳 {count} 个任务且最小间隔 {min_gap_sec} 秒。"
            )

        latest_anchor = end_ts - need_span
        anchors = sorted(random.randint(start_ts, latest_anchor) for _ in range(count))
        return [
            datetime.fromtimestamp(anchors[i] + i * min_gap_sec) for i in range(count)
        ]

    def _build_slot_tasks(
        self,
        slot: str,
        target_date: date,
        now: datetime,
        window: TimeWindow,
    ) -> List[PlannedTask]:
        end_dt = datetime.combine(target_date, window.end)
        if now > end_dt:
            logger.info("%s 签到窗口已过（%s），今日任务跳过。", slot, end_dt.strftime("%H:%M"))
            return []

        times = self._random_times_in_window_with_gap(
            target_date,
            window,
            count=len(self._accounts),
            min_gap_sec=self._min_account_task_gap_sec,
            not_before=now,
        )
        shuffled_accounts = list(self._accounts)
        random.shuffle(shuffled_accounts)
        tasks: List[PlannedTask] = []
        for account_info, planned_time in zip(shuffled_accounts, times):
            account_label = account_info["account"]
            task_id = f"{slot}:{account_label}"
            tasks.append(
                PlannedTask(
                    task_id=task_id,
                    slot=slot,
                    account_label=account_label,
                    planned_time=planned_time,
                    credentials=account_info,
                )
            )
        return tasks

    def _refresh_daily_plan_if_needed(self, now: datetime) -> None:
        today = now.date()
        if self._planned_date == today:
            return
        self._planned_date = today
        if not self._is_sign_in_day(today):
            self._planned_tasks = []
            self._executed_task_ids = set()
            self._failed_first_pass_task_ids = set()
            self._retry_completed_task_ids = set()
            self._retry_queue = []
            logger.info("今日不是签到日，已跳过今日全部签到任务。")
            return
        work_tasks = self._build_slot_tasks("work", today, now, self._work_window)
        off_work_tasks = self._build_slot_tasks("off_work", today, now, self._off_work_window)
        self._planned_tasks = sorted(
            [*work_tasks, *off_work_tasks],
            key=lambda task: task.planned_time,
        )
        self._executed_task_ids = set()
        self._failed_first_pass_task_ids = set()
        self._retry_completed_task_ids = set()
        self._retry_queue = []
        if not self._planned_tasks:
            logger.info("今日无可执行的签到任务。")
            return
        plan_summary = ", ".join(
            f"{task.slot}/{task.account_label}={task.planned_time.strftime('%H:%M:%S')}"
            for task in self._planned_tasks
        )
        logger.info("今日随机计划已生成: %s", plan_summary)

    def _is_sign_in_day(self, target_date: date) -> bool:
        """
        通过节假日接口判断是否签到日：
        type.type in {0, 3} -> 签到日。
        """
        date_text = target_date.strftime("%Y-%m-%d")
        api_url = self._holiday_api_url_template.format(date=date_text)
        try:
            raw = self._fetch_holiday_api_with_retry(api_url)
            data = json.loads(raw)
            type_obj = dict(data.get("type") or {})
            day_type = type_obj.get("type")
            is_sign_day = day_type in (0, 3)
            logger.info(
                "签到日判断: date=%s type=%s(%s) sign_day=%s",
                date_text,
                day_type,
                type_obj.get("name"),
                is_sign_day,
            )
            return is_sign_day
        except (URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError) as ex:
            logger.warning("签到日接口调用失败 date=%s url=%s error=%s", date_text, api_url, ex)
            if self._holiday_api_fail_open:
                logger.warning("holiday_api_fail_open=true，按签到日处理，避免漏签。")
                return True
            logger.warning("holiday_api_fail_open=false，按非签到日处理。")
            return False

    def _fetch_holiday_api_with_retry(self, api_url: str) -> str:
        """
        带浏览器请求头访问接口，减少被 403 风控拦截的概率。
        """
        # 旧：urllib 直接请求，无请求头，部分站点会返回 403。
        # 新：增加常见浏览器请求头，并支持轻量重试。
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json,text/plain,*/*",
            "Referer": "https://timor.tech/",
            "Connection": "close",
        }
        retries = max(1, self._holiday_api_retry_count)
        last_error: Exception | None = None
        for i in range(retries):
            try:
                req = Request(api_url, headers=headers, method="GET")
                with urlopen(req, timeout=self._holiday_api_timeout_sec) as resp:
                    return resp.read().decode("utf-8")
            except Exception as ex:
                last_error = ex
                if i < retries - 1:
                    time.sleep(1.2)
                    continue
                break
        raise RuntimeError(f"holiday api request failed: {last_error}")

    def _run_task(self, task: PlannedTask) -> None:
        logger.info(
            "开始执行[%s]账号[%s]签到流程，计划时间=%s",
            task.slot,
            task.account_label,
            task.planned_time.strftime("%H:%M:%S"),
        )
        self._automation.run_full_flow(
            credentials=task.credentials,
            task_label=f"{task.slot}/{task.account_label}",
        )
        self._executed_task_ids.add(task.task_id)
        logger.info("[%s]账号[%s]签到流程执行完成。", task.slot, task.account_label)

    def _is_primary_round_finished(self) -> bool:
        if not self._planned_tasks:
            return True
        primary_done_count = len(self._executed_task_ids | self._failed_first_pass_task_ids)
        return primary_done_count >= len(self._planned_tasks)

    def _run_retry_round_once(self) -> None:
        if not self._retry_queue:
            return
        logger.info("首轮账号已全部执行完成，开始重试队列（每账号仅重试1次）。")
        pending_retry_tasks = [
            task
            for task in self._retry_queue
            if task.task_id not in self._retry_completed_task_ids
        ]
        for task in pending_retry_tasks:
            try:
                logger.info(
                    "开始重试[%s]账号[%s]签到流程（仅此1次）。",
                    task.slot,
                    task.account_label,
                )
                self._run_task(task)
                logger.info(
                    "[%s]账号[%s]重试成功。",
                    task.slot,
                    task.account_label,
                )
            except Exception as ex:
                self._executed_task_ids.add(task.task_id)
                logger.exception(
                    "[%s][%s]重试失败（仅1次），流程终止并记录失败截图: %s",
                    task.slot,
                    task.account_label,
                    ex,
                )
                self._automation.capture_failure_screenshot_and_note(
                    account_label=task.account_label,
                    task_label=f"{task.slot}/{task.account_label}",
                    reason=str(ex),
                )
            finally:
                self._retry_completed_task_ids.add(task.task_id)
        self._retry_queue = [
            task
            for task in self._retry_queue
            if task.task_id not in self._retry_completed_task_ids
        ]

    def run_forever(self) -> None:
        if not self._enabled:
            logger.info("attendance_schedule.enabled 为 false，调度服务未启动。")
            return
        logger.info(
            "签到调度服务已启动，基础轮询=%s秒，空闲最长休眠=%s秒。",
            self._check_interval_sec,
            self._idle_sleep_max_sec,
        )
        while True:
            now = datetime.now()
            self._refresh_daily_plan_if_needed(now)
            for task in self._planned_tasks:
                if task.task_id in self._executed_task_ids:
                    continue
                if task.task_id in self._failed_first_pass_task_ids:
                    continue
                if now >= task.planned_time:
                    try:
                        self._run_task(task)
                    except Exception as ex:
                        self._failed_first_pass_task_ids.add(task.task_id)
                        self._retry_queue.append(task)
                        # 旧逻辑：下个轮询周期立刻反复重试（可能同一账号连续失败很多次）。
                        # 新逻辑：首轮先跑完全部账号，之后每个失败账号仅重试 1 次。
                        logger.exception(
                            "[%s][%s]签到流程首轮失败，已加入重试队列（待本轮账号完成后重试1次）: %s",
                            task.slot,
                            task.account_label,
                            ex,
                        )
            if self._is_primary_round_finished():
                self._run_retry_round_once()
            pending_times = [
                task.planned_time
                for task in self._planned_tasks
                if task.task_id not in self._executed_task_ids
                and task.task_id not in self._failed_first_pass_task_ids
            ]
            # 旧：固定 check_interval 轮询，空闲时会做大量无意义检查。
            # 新：按下次任务时间动态休眠；离任务远则长睡，临近则短轮询。
            if pending_times:
                now_after_check = datetime.now()
                seconds_to_next = max(
                    0.0, min((t - now_after_check).total_seconds() for t in pending_times)
                )
                sleep_sec = int(
                    max(
                        5,
                        min(
                            max(5, self._check_interval_sec),
                            self._idle_sleep_max_sec,
                            seconds_to_next if seconds_to_next > 0 else self._check_interval_sec,
                        ),
                    )
                )
            else:
                # 当天两次都完成后，按较长空闲节奏等待跨天。
                sleep_sec = int(max(30, min(self._idle_sleep_max_sec, 3600)))
            logger.debug("调度休眠 %s 秒后继续检查。", sleep_sec)
            time.sleep(sleep_sec)

    def run_once_now(self) -> None:
        """保留一次性执行入口，便于手工调试。"""
        # 旧：run_once 未显式指定账号，自动化层会走默认凭据（易与多账号配置冲突）
        # 新：多账号模式下，--once 固定只执行第一个账号
        first_account = self._accounts[0] if self._accounts else None
        self._automation.run_full_flow(
            credentials=first_account,
            task_label=f"once/{first_account['account']}" if first_account else "once",
        )

