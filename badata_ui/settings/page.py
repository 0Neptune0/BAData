from PySide6.QtCore import QEasingCurve, QRectF, QSize, QTimer, QVariantAnimation, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)
from badata.core.app_settings import (
    ACCENT_OPTIONS, CATALOG_VIEWS, DENSITY_OPTIONS, FONT_SCALE_OPTIONS, MOTION_OPTIONS, THEME_OPTIONS,
)
from badata_ui.common.static_copy import caption
from badata.i18n.i18n import tr
from badata_ui.motion import animation_duration, motion_policy
from badata_ui.theme import orbit_colors
from pathlib import Path


class FrostedSegmentedControl(QWidget):
    """航天仪表面板风格的分段滑块。

    一块可滑动的半透明高亮遮罩指示当前选项；点击任意分段即可切换，
    切换过程带有轻微的滑动动画。用于「界面外观」与「背景适应方式」等切换。
    """

    changed = Signal(object)  # 选中的 value

    def __init__(self, options, parent=None, *, swatches=()):
        super().__init__(parent)
        self._options = [(str(label), value) for label, value in options]
        self._swatches = swatches
        self._index = 0
        self._mask_pos = 0.0
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(30)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_value)
        motion_policy.changed.connect(self._on_motion_policy)

    # ---------- 数据 ----------
    def current_value(self):
        if not self._options:
            return None
        return self._options[self._index][1]

    def index_of_value(self, value):
        for i, (_, v) in enumerate(self._options):
            if v == value:
                return i
        return 0

    def set_index(self, index, animate=True):
        if not self._options:
            return
        index = max(0, min(len(self._options) - 1, int(index)))
        self._anim.stop()
        self._index = index
        duration = animation_duration(self, 140, spatial=True) if animate else 0
        if duration and self._mask_pos != index:
            self._anim.setDuration(duration)
            self._anim.setStartValue(float(self._mask_pos))
            self._anim.setEndValue(float(index))
            self._anim.start()
        else:
            self._mask_pos = float(index)
            self.update()

    def _on_motion_policy(self, _mode):
        self.set_index(self._index, animate=False)

    def hideEvent(self, event):
        self.set_index(self._index, animate=False)
        super().hideEvent(event)

    def _on_anim_value(self, value):
        self._mask_pos = float(value)
        self.update()

    # ---------- 尺寸与交互 ----------
    def sizeHint(self):
        font = self.font()
        font.setBold(True)
        metrics = QFontMetrics(font)
        text_w = max((metrics.horizontalAdvance(label) for label, _ in self._options), default=0)
        width = (text_w + (44 if self._swatches else 26)) * max(1, len(self._options))
        return QSize(max(140, width), max(30, metrics.height() + 12))

    def _index_at(self, x):
        count = max(1, len(self._options))
        segment = self.width() / count
        return max(0, min(count - 1, int(x / segment) if segment > 0 else 0))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._options:
            index = self._index_at(event.position().x())
            if index != self._index:
                self.set_index(index)
                self.changed.emit(self.current_value())
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        offsets = {Qt.Key_Left: -1, Qt.Key_Right: 1}
        if self._options and event.key() in offsets:
            previous = self._index
            self.set_index(previous + offsets[event.key()])
            if self._index != previous:
                self.changed.emit(self.current_value())
            event.accept()
            return
        super().keyPressEvent(event)

    # ---------- 绘制 ----------
    def paintEvent(self, event):
        if not self._options:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        colors = orbit_colors()

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = 5.0

        # 金属面板轨道
        track_fill = QColor(colors['strip'])
        track_border = QColor(colors['ochre'] if self.hasFocus() else colors['line'])
        painter.setPen(QPen(track_border, 1))
        painter.setBrush(track_fill)
        painter.drawRoundedRect(rect, radius, radius)

        count = len(self._options)
        seg_w = rect.width() / count

        # 滑动遮罩：半透明高亮
        mask_w = seg_w - 6
        mask_h = rect.height() - 6
        mask_x = rect.left() + 3 + self._mask_pos * seg_w
        mask_rect = QRectF(mask_x, rect.top() + 3, mask_w, mask_h)
        mask_radius = 3.0
        mask_fill = QColor(colors['selected'])
        mask_border = QColor(colors['key'])
        painter.setPen(QPen(mask_border, 1))
        painter.setBrush(mask_fill)
        painter.drawRoundedRect(mask_rect, mask_radius, mask_radius)

        # 文本
        base_text = QColor(colors['soft'])
        active_text = QColor(colors['key'])
        font = self.font()
        for i, (label, _) in enumerate(self._options):
            cell = QRectF(rect.left() + seg_w * i, rect.top(), seg_w, rect.height())
            font.setBold(i == self._index)
            painter.setFont(font)
            if self._swatches:
                size = 13
                x = max(cell.left() + 6, cell.center().x() - (painter.fontMetrics().horizontalAdvance(label) + 19) / 2)
                painter.fillRect(QRectF(x, cell.center().y() - size / 2, size, size), QColor(self._swatches[i]))
                cell.adjust(19, 0, 0, 0)
            painter.setPen(active_text if i == self._index else base_text)
            painter.drawText(cell, Qt.AlignCenter, painter.fontMetrics().elidedText(label, Qt.ElideRight, int(cell.width()) - 8))


class SettingsPage(QWidget):
    """应用设置页：语言、界面外观、自定义背景（独立页面，非标签页）。"""

    language_changed = Signal(str)
    theme_changed = Signal(str)
    accent_changed = Signal(str)
    density_changed = Signal(str)
    catalog_view_changed = Signal(str)
    help_requested = Signal()
    dps_target_requested = Signal()
    font_scale_changed = Signal(int)
    motion_changed = Signal(str)
    background_changed = Signal(str)
    background_view_changed = Signal()
    unity_resource_requested = Signal(str)
    back_requested = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.detach_pinned = True

        page_layout = QVBoxLayout(self)
        page_layout.setContentsMargins(0, 0, 0, 0)
        scroll_area = QScrollArea(self)
        scroll_area.setWidgetResizable(True)
        page_layout.addWidget(scroll_area)
        content_widget = QWidget()
        scroll_area.setWidget(content_widget)
        root = QVBoxLayout(content_widget)
        self.root = root
        self._preferences = {}

        # 顶部：返回按钮 + 标题
        top_row = QHBoxLayout()
        self.back_btn = QPushButton("\u2190 " + tr("返回"))
        self.back_btn.clicked.connect(self.back_requested.emit)
        top_row.addWidget(self.back_btn)
        title = QLabel(tr("应用设置"))
        title.setProperty('orbit', 'title')
        top_row.addWidget(title)
        top_row.addStretch()
        shortcuts = QPushButton(caption(('查看快捷键', 'Keyboard shortcuts')))
        shortcuts.clicked.connect(lambda: self.help_requested.emit())
        top_row.addWidget(shortcuts)
        target = QPushButton(caption(('调整 DPS 目标', 'Edit DPS target')))
        target.clicked.connect(lambda: self.dps_target_requested.emit())
        top_row.addWidget(target)
        root.addLayout(top_row)

        # ---- 语言：两个按钮 ----
        lang_group = QGroupBox(tr("语言"))
        lang_layout = QVBoxLayout(lang_group)
        lang_hint = QLabel(tr("选择界面语言，切换后界面会立即刷新。"))
        lang_hint.setWordWrap(True)
        lang_layout.addWidget(lang_hint)
        lang_buttons = QHBoxLayout()
        self.lang_group = QButtonGroup(self)
        self.lang_group.setExclusive(True)
        self.zh_btn = QPushButton(tr("中文"))
        self.en_btn = QPushButton("English")
        for btn, code in ((self.zh_btn, "zh"), (self.en_btn, "en")):
            btn.setCheckable(True)
            btn.setProperty("lang_code", code)
            self.lang_group.addButton(btn)
            lang_buttons.addWidget(btn)
        lang_buttons.addStretch()
        self.lang_group.buttonClicked.connect(self._on_language)
        lang_layout.addLayout(lang_buttons)
        root.addWidget(lang_group)
        current_lang = self.settings.get("language", "zh")
        (self.en_btn if current_lang == "en" else self.zh_btn).setChecked(True)

        theme_group = QGroupBox(tr("界面外观"))
        theme_layout = QVBoxLayout(theme_group)
        display = QGridLayout()
        display.setColumnStretch(1, 1)
        theme_layout.addLayout(display)

        def preference(key, title, labels, values, callback, swatches=()):
            index = len(self._preferences)
            label = QLabel(caption(title))
            control = FrostedSegmentedControl(zip(map(caption, labels), values), swatches=swatches)
            self._preferences[key] = control
            control.setAccessibleName(label.text())
            label.setBuddy(control)
            control.changed.connect(callback)
            display.addWidget(label, index, 0)
            display.addWidget(control, index, 1, Qt.AlignRight)
            return control

        self.theme_control = preference(
            'theme', ('座舱配色', 'Cockpit theme'),
            (('跟随系统', 'System'), ('月白日间', 'Lunar day'), ('石墨夜间', 'Graphite night')),
            THEME_OPTIONS, self.theme_changed.emit)
        self.accent_control = preference(
            'accent', ('强调色', 'Accent'),
            (('任务橙', 'Mission orange'), ('冰川蓝', 'Glacier blue'), ('琥珀金', 'Amber')),
            ACCENT_OPTIONS, self.accent_changed.emit, ('#FA6B36', '#57A9C8', '#E2A339'))
        self.density_control = preference(
            'density', ('信息密度', 'Density'), (('标准', 'Standard'), ('紧凑', 'Compact')),
            DENSITY_OPTIONS, self.density_changed.emit)
        self.catalog_control = preference(
            'catalog_view', ('图鉴默认视图', 'Default catalog view'),
            (('图鉴', 'Gallery'), ('紧凑', 'Compact'), ('参数表', 'Table')),
            CATALOG_VIEWS, self._on_catalog_view)
        self.sync_preferences()
        font_row = QHBoxLayout()
        font_label = QLabel(tr("界面字号"))
        self.font_scale_combo = QComboBox()
        self.font_scale_combo.setAccessibleName(font_label.text())
        self.font_scale_combo.setToolTip(tr("调整界面文字大小，不改变图表数据比例。"))
        font_label.setBuddy(self.font_scale_combo)
        for scale in FONT_SCALE_OPTIONS:
            self.font_scale_combo.addItem(f"{scale}%", scale)
        self.font_scale_combo.setCurrentIndex(self.font_scale_combo.findData(self.settings.get("font_scale")))
        self.font_scale_combo.currentIndexChanged.connect(
            lambda index: self.font_scale_changed.emit(self.font_scale_combo.itemData(index)))
        font_row.addWidget(font_label)
        font_row.addWidget(self.font_scale_combo)
        font_row.addStretch()
        theme_layout.addLayout(font_row)
        motion_row = QHBoxLayout()
        motion_label = QLabel(tr("界面动效"))
        self.motion_combo = QComboBox()
        self.motion_combo.setAccessibleName(motion_label.text())
        self.motion_combo.setToolTip(tr("减少或关闭滑动与过渡，不影响功能。"))
        motion_label.setBuddy(self.motion_combo)
        for mode, label in zip(MOTION_OPTIONS, ("跟随系统", "减少动效", "关闭动效")):
            self.motion_combo.addItem(tr(label), mode)
        self.motion_combo.setCurrentIndex(self.motion_combo.findData(self.settings.get("motion")))
        self.motion_combo.currentIndexChanged.connect(
            lambda index: self.motion_changed.emit(self.motion_combo.itemData(index)))
        motion_row.addWidget(motion_label)
        motion_row.addWidget(self.motion_combo)
        motion_row.addStretch()
        theme_layout.addLayout(motion_row)
        root.addWidget(theme_group)

        # ---- 自定义背景 ----
        bg_group = QGroupBox(tr("自定义背景"))
        bg_layout = QVBoxLayout(bg_group)
        bg_hint = QLabel(tr("选择一张图片作为窗口背景，面板会半透明以透出背景。"))
        bg_hint.setWordWrap(True)
        bg_layout.addWidget(bg_hint)

        btn_row = QHBoxLayout()
        self.choose_btn = QPushButton(tr("选择图片..."))
        self.choose_btn.clicked.connect(self._on_choose_background)
        self.clear_btn = QPushButton(tr("清除背景"))
        self.clear_btn.clicked.connect(self._on_clear_background)
        btn_row.addWidget(self.choose_btn)
        btn_row.addWidget(self.clear_btn)
        btn_row.addStretch()
        bg_layout.addLayout(btn_row)

        self.bg_status = QLabel()
        self.bg_status.setWordWrap(True)
        bg_layout.addWidget(self.bg_status)

        # ---- 背景尺寸与位置（自由调节） ----
        self.bg_view_widget = QWidget()
        view_layout = QVBoxLayout(self.bg_view_widget)
        view_layout.setContentsMargins(0, 4, 0, 0)
        view_layout.setSpacing(6)
        view_title = QLabel(tr("背景尺寸与位置"))
        view_title.setStyleSheet("font-weight: bold;")
        view_layout.addWidget(view_title)

        view_grid = QGridLayout()
        view_grid.setHorizontalSpacing(10)
        view_grid.setVerticalSpacing(6)
        view_grid.addWidget(QLabel(tr("适应方式:")), 0, 0)
        # 半透明毛玻璃分段滑块：覆盖 / 包含 / 拉伸 / 平铺
        self.fit_control = FrostedSegmentedControl([
            (tr("覆盖"), "cover"),
            (tr("包含"), "contain"),
            (tr("拉伸"), "fill"),
            (tr("平铺"), "tile"),
        ])
        self.fit_control.setToolTip(tr("覆盖 (裁剪填满) / 包含 (完整显示) / 拉伸 (铺满窗口) / 平铺 (重复)"))
        view_grid.addWidget(self.fit_control, 0, 1, 1, 3, Qt.AlignLeft)
        self.scale_slider, self.scale_value = self._add_slider_row(
            view_grid, 1, tr("缩放:"), 10, 300)
        self.offset_x_slider, self.offset_x_value = self._add_slider_row(
            view_grid, 2, tr("水平位置:"), -100, 100)
        self.offset_y_slider, self.offset_y_value = self._add_slider_row(
            view_grid, 3, tr("垂直位置:"), -100, 100)
        view_grid.setColumnStretch(1, 1)
        view_layout.addLayout(view_grid)

        reset_row = QHBoxLayout()
        self.reset_view_btn = QPushButton(tr("重置背景视图"))
        self.reset_view_btn.clicked.connect(self._reset_background_view)
        reset_row.addWidget(self.reset_view_btn)
        hint = QLabel(tr("用滑条自由调整背景大小与位置。"))
        hint.setWordWrap(True)
        reset_row.addWidget(hint, 1)
        view_layout.addLayout(reset_row)
        bg_layout.addWidget(self.bg_view_widget)

        self._init_bg_view_controls()
        self._update_bg_status()
        root.addWidget(bg_group)

        # ---- Unity 资源数据 ----
        resource_group = QGroupBox(tr("Unity 资源数据"))
        resource_layout = QVBoxLayout(resource_group)
        resource_hint = QLabel(tr("设置 data.unity3d 或游戏数据目录，提取 PlanesConfig 等通用单位配置。"))
        resource_hint.setWordWrap(True)
        resource_layout.addWidget(resource_hint)
        resource_path_row = QHBoxLayout()
        self.resource_path_edit = QLineEdit(self.settings.get("unity_resource_path", ""))
        self.resource_path_edit.setPlaceholderText(tr("资源包文件或游戏数据目录"))
        resource_path_row.addWidget(self.resource_path_edit, 1)
        self.resource_file_btn = QPushButton(tr("选择文件..."))
        self.resource_file_btn.clicked.connect(self._on_choose_resource_file)
        resource_path_row.addWidget(self.resource_file_btn)
        self.resource_dir_btn = QPushButton(tr("选择目录..."))
        self.resource_dir_btn.clicked.connect(self._on_choose_resource_directory)
        resource_path_row.addWidget(self.resource_dir_btn)
        resource_layout.addLayout(resource_path_row)
        resource_action_row = QHBoxLayout()
        self.resource_extract_btn = QPushButton(tr("提取资源数据"))
        self.resource_extract_btn.clicked.connect(self._on_extract_resources)
        resource_action_row.addWidget(self.resource_extract_btn)
        self.resource_status = QLabel(tr("尚未提取 Unity 资源数据。"))
        self.resource_status.setWordWrap(True)
        resource_action_row.addWidget(self.resource_status, 1)
        resource_layout.addLayout(resource_action_row)
        root.addWidget(resource_group)

        root.addStretch()

    def _add_slider_row(self, grid, row, label_text, minimum, maximum):
        grid.addWidget(QLabel(label_text), row, 0)
        slider = QSlider(Qt.Horizontal)
        slider.setRange(minimum, maximum)
        slider.setSingleStep(1)
        slider.setPageStep(10)
        grid.addWidget(slider, row, 1)
        value_label = QLabel("")
        value_label.setMinimumWidth(48)
        value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        grid.addWidget(value_label, row, 2)
        return slider, value_label

    def _init_bg_view_controls(self):
        fit = self.settings.get("background_fit", "cover")
        self.fit_control.set_index(self.fit_control.index_of_value(fit), animate=False)
        self.scale_slider.setValue(int(round(float(self.settings.get("background_scale", 1.0)) * 100)))
        self.offset_x_slider.setValue(int(round(float(self.settings.get("background_offset_x", 0.0)) * 100)))
        self.offset_y_slider.setValue(int(round(float(self.settings.get("background_offset_y", 0.0)) * 100)))
        self._refresh_bg_value_labels()
        self._update_bg_controls_enabled()
        # 初始化完成后再连接，避免初始赋值触发写盘与重绘。
        self.fit_control.changed.connect(self._on_bg_view_changed)
        self.scale_slider.valueChanged.connect(self._on_bg_view_changed)
        self.offset_x_slider.valueChanged.connect(self._on_bg_view_changed)
        self.offset_y_slider.valueChanged.connect(self._on_bg_view_changed)
        # 松开滑条时立即落盘，避免刚调完就关闭程序导致未保存。
        for slider in (self.scale_slider, self.offset_x_slider, self.offset_y_slider):
            slider.sliderReleased.connect(self.settings.save)

    def _refresh_bg_value_labels(self):
        self.scale_value.setText(f"{self.scale_slider.value()}%")
        self.offset_x_value.setText(f"{self.offset_x_slider.value()}%")
        self.offset_y_value.setText(f"{self.offset_y_slider.value()}%")

    def _update_bg_controls_enabled(self):
        enabled = bool(self.settings.get("background", ""))
        if hasattr(self, "bg_view_widget"):
            self.bg_view_widget.setEnabled(enabled)

    def _on_bg_view_changed(self, *_):
        # 拖动滑条时先只更新内存值并即时预览，短暂延迟后再写盘，避免频繁 IO。
        self.settings.data["background_fit"] = self.fit_control.current_value() or "cover"
        self.settings.data["background_scale"] = self.scale_slider.value() / 100.0
        self.settings.data["background_offset_x"] = self.offset_x_slider.value() / 100.0
        self.settings.data["background_offset_y"] = self.offset_y_slider.value() / 100.0
        self._refresh_bg_value_labels()
        self.background_view_changed.emit()
        if not hasattr(self, "_bg_save_timer"):
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(400)
            timer.timeout.connect(self.settings.save)
            self._bg_save_timer = timer
        self._bg_save_timer.start()

    def _reset_background_view(self):
        self.settings.set("background_fit", "cover")
        self.settings.set("background_scale", 1.0)
        self.settings.set("background_offset_x", 0.0)
        self.settings.set("background_offset_y", 0.0)
        self.scale_slider.blockSignals(True)
        self.offset_x_slider.blockSignals(True)
        self.offset_y_slider.blockSignals(True)
        self.fit_control.set_index(self.fit_control.index_of_value("cover"), animate=False)
        self.scale_slider.setValue(100)
        self.offset_x_slider.setValue(0)
        self.offset_y_slider.setValue(0)
        self.scale_slider.blockSignals(False)
        self.offset_x_slider.blockSignals(False)
        self.offset_y_slider.blockSignals(False)
        self._refresh_bg_value_labels()
        self.background_view_changed.emit()

    def _update_bg_status(self):
        path = self.settings.get("background", "")
        if path:
            self.bg_status.setText(f"{tr('当前背景: ')}{Path(path).name}")
        else:
            self.bg_status.setText(tr("未设置背景（使用纯色背景）"))

    def _selected_lang(self):
        return self.settings.get("language", "zh")

    def _on_language(self, button):
        self.language_changed.emit(button.property("lang_code"))

    def sync_preferences(self):
        for key, control in self._preferences.items():
            value = self.settings.get(key)
            if control.current_value() != value:
                control.set_index(control.index_of_value(value), animate=False)
            control.update()
        compact = self.settings.get('density') == 'compact'
        padding = 11 if compact else 18
        self.root.setContentsMargins(padding, padding, padding, padding)
        self.root.setSpacing(9 if compact else 14)

    def _on_catalog_view(self, mode):
        self.settings.set('catalog_view', mode)
        self.catalog_view_changed.emit(mode)

    def _on_choose_background(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("自定义背景"), "", tr("图片文件 (*.png *.jpg *.jpeg *.bmp *.gif *.webp)")
        )
        if not path:
            return
        pixmap = QPixmap(path)
        if pixmap.isNull():
            self.bg_status.setText(tr("无法加载所选图片"))
            return
        self.settings.set("background", path)
        self._update_bg_status()
        self._update_bg_controls_enabled()
        self.background_changed.emit(path)

    def _on_clear_background(self):
        self.settings.set("background", "")
        self._update_bg_status()
        self._update_bg_controls_enabled()
        self.background_changed.emit("")

    def _set_resource_path(self, path):
        if path:
            self.resource_path_edit.setText(path)
            self.settings.set("unity_resource_path", path)

    def _on_choose_resource_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("选择 Unity 资源包"), "",
            tr("Unity 资源 (*.unity3d *.bundle *.assetbundle);;所有文件 (*)")
        )
        self._set_resource_path(path)

    def _on_choose_resource_directory(self):
        path = QFileDialog.getExistingDirectory(self, tr("选择游戏数据目录"), "")
        self._set_resource_path(path)

    def _on_extract_resources(self):
        path = self.resource_path_edit.text().strip()
        if not path:
            self.show_resource_error(tr("请先设置资源包或游戏数据目录。"))
            return
        self.settings.set("unity_resource_path", path)
        self.resource_extract_btn.setEnabled(False)
        self.resource_status.setStyleSheet("color: #F2A900;")
        self.resource_status.setText(tr("正在读取 Unity 资源，请稍候..."))
        self.unity_resource_requested.emit(path)

    def show_resource_status(self, text):
        if hasattr(self, "resource_status"):
            self.resource_status.setStyleSheet("color: #27D7C4;")
            self.resource_status.setText(str(text))
        if hasattr(self, "resource_extract_btn"):
            self.resource_extract_btn.setEnabled(True)

    def show_resource_progress(self, text):
        if hasattr(self, "resource_status"):
            self.resource_status.setStyleSheet("color: #F2A900;")
            self.resource_status.setText(str(text))

    def show_resource_error(self, text):
        if hasattr(self, "resource_status"):
            self.resource_status.setStyleSheet("color: #C43D2F;")
            self.resource_status.setText(str(text))
        if hasattr(self, "resource_extract_btn"):
            self.resource_extract_btn.setEnabled(True)
