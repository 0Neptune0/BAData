from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap
from badata.i18n.i18n import tr
from badata_ui.motion import motion_policy
from badata_ui.theme import Appearance, refresh_window


class WindowAppearance:
    """shell / appearance behavior for MainWindow."""

    def _rebuild_after_language(self):
        self._language_refresh_pending = False
        self.setUpdatesEnabled(False)
        try:
            self._translate_mod_selector()
            self._translate_navigation()
            self.home_page.retranslate_ui()
            self._update_dps_target_button()
            self._sync_header()
            self._update_data_source_status()
            self.page_manager.retranslate()
            old_settings, old_help = self.settings_page, self.help_page
            self.settings_page = self._make_settings_page()
            if self._loaded_unity_resource_count:
                self.settings_page.show_resource_status(
                    f"{tr('已加载 ')}{self._loaded_unity_resource_count}{tr(' 个 Unity 资源对象。')}\n"
                    f"{self.dm.data_source_status()}"
                )
            self.help_page = self._make_help_page()
            self.stack.addWidget(self.settings_page)
            self.stack.addWidget(self.help_page)
            self.stack.setCurrentWidget(self.settings_page)
            for page in (old_settings, old_help):
                self.stack.removeWidget(page)
                page.deleteLater()
            self.help_button.setToolTip(f'{tr("帮助")} (F1)')
            self.settings_button.setToolTip(tr("设置"))
        finally:
            self.setUpdatesEnabled(True)

    def _on_theme_changed(self, theme):
        self._set_display('theme', theme)

    def _on_accent_changed(self, accent):
        self._set_display('accent', accent)

    def _on_density_changed(self, density):
        self._set_display('density', density)

    def _set_display(self, key, value):
        if value != self.settings.get(key):
            self.settings.set(key, value)
            self._refresh_appearance()

    def _on_system_theme(self, scheme):
        if self.settings.get('theme') == 'system':
            self._refresh_appearance()

    def _on_motion_changed(self, mode):
        if mode != self.settings.get("motion"):
            self.settings.set("motion", mode)
            motion_policy.set_mode(mode)

    def _on_font_scale_changed(self, scale):
        self._set_display('font_scale', scale)

    def _refresh_appearance(self):
        if not hasattr(self, '_scheme_connection'):
            self._scheme_connection = QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_system_theme)
        state = Appearance.from_settings(self.settings, self._background_pixmap is not None)
        refresh_window(self, state)
        self.settings_page.sync_preferences()
        self._sync_appearance()
        self.update()

    def _on_background_view_changed(self):
        self.update()

    def apply_background(self, path):
        """应用或清除窗口背景图，并刷新全局样式表的半透明叠加。"""
        pixmap = None
        if path:
            candidate = QPixmap(path)
            if not candidate.isNull():
                pixmap = candidate
            else:
                self.settings.set("background", "")
        self._background_pixmap = pixmap
        self._background_cache = None
        self._refresh_appearance()

    def _scaled_background(self, width, height):
        # Keep at most one normal-sized raster. A zoomed panorama is drawn
        # straight to the clipped viewport rather than allocated at full size.
        key = (self._background_pixmap.cacheKey(), width, height)
        if width * height > 8_388_608:
            self._background_cache = None
            return None
        if self._background_cache is None or self._background_cache[0] != key:
            scaled = self._background_pixmap.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self._background_cache = key, scaled
        return self._background_cache[1]

    def _background_target_size(self):
        """按适应方式与缩放倍率计算背景图的目标绘制尺寸。"""
        pixmap = self._background_pixmap
        win_w = max(1, self.width())
        win_h = max(1, self.height())
        pw = max(1, pixmap.width())
        ph = max(1, pixmap.height())
        mode = self.settings.get("background_fit", "cover")
        try:
            scale = float(self.settings.get("background_scale", 1.0))
        except (TypeError, ValueError):
            scale = 1.0
        scale = max(0.05, min(8.0, scale))

        if mode == "fill":
            base_w, base_h = win_w, win_h
        elif mode == "contain":
            ratio = min(win_w / pw, win_h / ph)
            base_w, base_h = pw * ratio, ph * ratio
        else:  # cover（平铺模式也以 cover 尺寸为单块基准）
            ratio = max(win_w / pw, win_h / ph)
            base_w, base_h = pw * ratio, ph * ratio
        return max(1, int(round(base_w * scale))), max(1, int(round(base_h * scale)))

    def _background_offsets(self):
        try:
            ox = float(self.settings.get("background_offset_x", 0.0))
        except (TypeError, ValueError):
            ox = 0.0
        try:
            oy = float(self.settings.get("background_offset_y", 0.0))
        except (TypeError, ValueError):
            oy = 0.0
        return max(-5.0, min(5.0, ox)), max(-5.0, min(5.0, oy))

    def paintEvent(self, event):
        if self._background_pixmap is not None and not self._background_pixmap.isNull():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            target_w, target_h = self._background_target_size()
            scaled = self._scaled_background(target_w, target_h)
            ox, oy = self._background_offsets()
            x = (self.width() - target_w) // 2 + int(round(ox * self.width()))
            y = (self.height() - target_h) // 2 + int(round(oy * self.height()))

            tile = self.settings.get('background_fit', 'cover') == 'tile'
            if scaled is None:
                xs = range(-(-x % target_w), self.width(), target_w) if tile else (x,)
                ys = range(-(-y % target_h), self.height(), target_h) if tile else (y,)
                for yy in ys:
                    for xx in xs:
                        painter.drawPixmap(xx, yy, target_w, target_h, self._background_pixmap)
            elif tile:
                painter.drawTiledPixmap(0, 0, self.width(), self.height(), scaled, -x % target_w, -y % target_h)
            else:
                painter.drawPixmap(x, y, scaled)
            painter.end()
        super().paintEvent(event)
