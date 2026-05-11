# -*- coding: utf-8 -*-
from __future__ import annotations

import contextvars
import logging

_account_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "log_account",
    default="",
)


def set_log_account(account: str) -> contextvars.Token[str]:
    return _account_var.set((account or "").strip())


def reset_log_account(token: contextvars.Token[str]) -> None:
    _account_var.reset(token)


def current_account_tag() -> str:
    account = _account_var.get().strip()
    return f"[{account}]" if account else ""


class AccountContextFilter(logging.Filter):
    """Inject account_tag field into each log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.account_tag = current_account_tag()
        return True
