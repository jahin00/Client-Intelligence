"""Small key/value store for local app settings. Secret values are never returned by the API."""
from __future__ import annotations

from sqlalchemy.orm import Session

from .models import AppSetting


def get_setting(s: Session, key: str, default: str = "") -> str:
    row = s.get(AppSetting, key)
    return row.value if row and row.value is not None else default


def set_setting(s: Session, key: str, value: str) -> None:
    row = s.get(AppSetting, key)
    if row is None:
        s.add(AppSetting(key=key, value=value))
    else:
        row.value = value
