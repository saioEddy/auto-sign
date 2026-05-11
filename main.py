# -*- coding: utf-8 -*-
"""
入口：程序会先检查并自动拉起微信，再继续后续登录流程。

用法:
  pip install -r requirements.txt
  copy config.example.yaml config.yaml
  编辑 config.yaml
  python main.py
"""

from __future__ import annotations

import argparse
import atexit
import logging
import os
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

import yaml

from services.attendance_scheduler_service import AttendanceSchedulerService
from services.log_context import AccountContextFilter, reset_log_account, set_log_account


# ---------------------------------------------------------------------------
# 路径常量：默认日志/PID 目录都放在脚本同级目录下
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_LOG_DIR = SCRIPT_DIR / "logs"
DEFAULT_PID_FILE = SCRIPT_DIR / "app.pid"


def _load_config(path: Path) -> dict:
    if not path.is_file():
        raise FileNotFoundError(
            f"未找到配置文件: {path}\n请先复制 config.example.yaml 为 config.yaml 并填写。"
        )
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


# ---------------------------------------------------------------------------
# 新增：日志初始化（控制台 + 文件，按天滚动，保留 14 天）
# ---------------------------------------------------------------------------
def _setup_logging(log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "app.log"

    fmt = logging.Formatter(
        fmt="%(asctime)s%(account_tag)s [%(levelname)s] %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)

    # 旧实现（pythonw 启动时 sys.stdout 为 None，会直接抛 AttributeError 并使进程退出）：
    # stream_handler = logging.StreamHandler(sys.stdout)
    # stream_handler.setFormatter(fmt)
    # root.addHandler(stream_handler)

    # 新实现：仅在有可写控制台时才加 StreamHandler，避免 pythonw 后台启动崩溃。
    console_stream = sys.stdout if sys.stdout is not None else sys.stderr
    if console_stream is not None:
        try:
            stream_handler = logging.StreamHandler(console_stream)
            stream_handler.addFilter(AccountContextFilter())
            stream_handler.setFormatter(fmt)
            root.addHandler(stream_handler)
        except Exception:
            # 没有控制台（pythonw 完全脱离），忽略，仅写文件
            pass

    file_handler = TimedRotatingFileHandler(
        filename=str(log_file),
        when="midnight",
        interval=1,
        backupCount=14,
        encoding="utf-8",
        utc=False,
    )
    file_handler.suffix = "%Y-%m-%d"
    file_handler.addFilter(AccountContextFilter())
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)


# ---------------------------------------------------------------------------
# 新增：PID 文件管理（用于配套 start/stop/status 脚本）
# ---------------------------------------------------------------------------
def _write_pid_file(pid_file: Path) -> None:
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    def _cleanup() -> None:
        try:
            if pid_file.is_file():
                current = pid_file.read_text(encoding="utf-8").strip()
                if current == str(os.getpid()):
                    pid_file.unlink(missing_ok=True)
        except Exception:
            pass

    atexit.register(_cleanup)


def main() -> int:
    # 旧实现仅输出到控制台，不利于后台运行排查问题，保留作参考：
    # logging.basicConfig(
    #     level=logging.INFO,
    #     format="%(asctime)s [%(levelname)s] %(message)s",
    #     datefmt="%H:%M:%S",
    # )

    parser = argparse.ArgumentParser(description="微信 PC 灵当 CRM 自动登录/签到辅助")
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=SCRIPT_DIR / "config.yaml",
        help="配置文件路径（默认当前目录 config.yaml）",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="仅立即执行一次签到流程（默认启动常驻调度服务）",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=DEFAULT_LOG_DIR,
        help="日志输出目录（默认脚本同级目录 logs/）",
    )
    parser.add_argument(
        "--pid-file",
        type=Path,
        default=DEFAULT_PID_FILE,
        help="PID 文件路径（默认脚本同级目录 app.pid，配合 stop/status 脚本使用）",
    )
    parser.add_argument(
        "--no-pid",
        action="store_true",
        help="不写 PID 文件（用于前台调试运行）",
    )
    args = parser.parse_args()

    _setup_logging(args.log_dir)
    if not args.no_pid:
        _write_pid_file(args.pid_file)

    logging.info("==== 启动签到服务  PID=%s  log_dir=%s ====", os.getpid(), args.log_dir)

    try:
        cfg = _load_config(args.config)
        # 若 assets_dir 为相对路径，相对于配置文件所在目录解析更直观
        assets = cfg.get("assets_dir", ".")
        base = args.config.resolve().parent
        cfg["assets_dir"] = str((base / assets).resolve())
        service = AttendanceSchedulerService(cfg)
        if args.once:
            once_account = ""
            credentials = dict(cfg.get("credentials", {}))
            accounts = credentials.get("accounts")
            if isinstance(accounts, list) and accounts:
                once_account = str(dict(accounts[0] or {}).get("account", "")).strip()
            if not once_account:
                once_account = str(credentials.get("account", "")).strip()
            token = set_log_account(once_account)
            try:
                service.run_once_now()
                logging.info("流程执行完毕。")
            finally:
                reset_log_account(token)
        else:
            service.run_forever()
    except KeyboardInterrupt:
        logging.warning("收到中断信号，准备退出。")
        return 0
    except Exception as e:
        logging.exception("执行失败: %s", e)
        return 1
    if not args.once:
        logging.info("流程执行完毕。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
