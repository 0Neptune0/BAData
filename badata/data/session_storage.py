"""Persistence for the existing JSON list. A failed write leaves session state intact."""
import json

from badata.core.storage_paths import write_json_atomic
from badata.i18n.i18n import tr


def load_blacklist(path):
    try:
        if path.exists():
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return [int(x) for x in data if str(x).isdigit()]
    except Exception as e:
        print(f"{tr('加载弹药黑名单失败: ')}{e}")
    return []


def save_blacklist(path, values):
    try:
        write_json_atomic(path, values)
    except Exception as e:
        print(f"{tr('保存弹药黑名单失败: ')}{e}")
