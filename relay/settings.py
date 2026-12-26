"""界面上次输入的保存与读取。

存成 JSON，放在当前用户自己的配置目录里。不用 pickle（读取时能执行任意代码），
也不放系统临时目录（同机其他用户可以抢先写入）。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_DIR_NAME = 'visa-mapping-tool'
FILE_NAME = 'settings.json'


def settings_path() -> Path:
    if sys.platform == 'win32':
        base = os.environ.get('APPDATA') or Path.home() / 'AppData' / 'Roaming'
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    else:
        xdg = os.environ.get('XDG_CONFIG_HOME', '')
        base = xdg if os.path.isabs(xdg) else Path.home() / '.config'
    return Path(base) / APP_DIR_NAME / FILE_NAME


def load() -> dict:
    """读取失败或内容不对时返回空字典。"""
    try:
        with settings_path().open(encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(data: dict) -> None:
    """尽力保存；写不进去不影响映射功能。"""
    path = settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass
