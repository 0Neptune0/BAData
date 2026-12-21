"""本地应用设置及其默认值。"""

import json
from pathlib import Path

from badata.core.storage_paths import write_json_atomic


FONT_SCALE_OPTIONS = (90, 100, 110, 120, 130, 150)
DEFAULT_FONT_SCALE = 100
MOTION_OPTIONS = ('system', 'reduced', 'off')
THEME_OPTIONS = ('system', 'light', 'dark')
ACCENT_OPTIONS = ('orange', 'blue', 'amber')
DENSITY_OPTIONS = ('standard', 'compact')
CATALOG_VIEWS = ('cards', 'compact', 'table')
ORDNANCE_VIEWS = ('cards', 'compact', 'list')

DEFAULT_SETTINGS = {
    "language": "zh",
    "theme": "system",
    "accent": "orange",
    "density": "standard",
    "catalog_view": "cards",
    "weapon_catalog_view": "cards",
    "ammo_catalog_view": "cards",
    "catalog_card_fields": {},
    "font_scale": DEFAULT_FONT_SCALE,
    "motion": "system",
    "background": "",
    "mod_folder": "",
    # 背景图的适应方式与自由缩放/位移。
    "background_fit": "cover",        # cover / contain / fill / tile
    "background_scale": 1.0,          # 相对适应尺寸的缩放倍率
    "background_offset_x": 0.0,       # 相对窗口宽度的水平偏移 (-1.0 ~ 1.0)
    "background_offset_y": 0.0,       # 相对窗口高度的垂直偏移 (-1.0 ~ 1.0)
    "unity_resource_path": "",        # Unity 资源包 / 游戏数据目录
    "deck_editor_layout": None,
    "catalog_widths": {},
    "catalog_search": {},
    "unit_filters": {},
    "recent_replays": [],
    # 是否已查看过首次运行引导（帮助页）。
    "help_seen": False,
    # 是否已观看首次运行分步高亮引导。
    "tour_seen": False,
}


class AppSettings:
    """读写本地 settings.json 的应用设置。"""

    def __init__(self, data_dir):
        self.path = Path(data_dir) / "settings.json"
        self.on_save_error = None
        self.data = dict(DEFAULT_SETTINGS)
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                for key in DEFAULT_SETTINGS:
                    if key in loaded:
                        self.data[key] = loaded[key]
                scale = self.data["font_scale"]
                if type(scale) is not int or scale not in FONT_SCALE_OPTIONS:
                    self.data["font_scale"] = DEFAULT_FONT_SCALE
                for key, choices in (('motion', MOTION_OPTIONS), ('theme', THEME_OPTIONS),
                                     ('accent', ACCENT_OPTIONS), ('density', DENSITY_OPTIONS),
                                     ('catalog_view', CATALOG_VIEWS), ('weapon_catalog_view', ORDNANCE_VIEWS),
                                     ('ammo_catalog_view', ORDNANCE_VIEWS)):
                    if self.data[key] not in choices:
                        self.data[key] = DEFAULT_SETTINGS[key]
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            write_json_atomic(self.path, self.data)
        except (OSError, ValueError) as error:
            if self.on_save_error is not None:
                self.on_save_error(error)
            else:
                raise

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self.save()
