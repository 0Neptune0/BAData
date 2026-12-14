from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, QTimer, QVariantAnimation, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)
from badata.core.app_settings import FONT_SCALE_OPTIONS, MOTION_OPTIONS
from badata.i18n.i18n import tr
from badata_ui.motion import animation_duration, motion_policy
from badata_ui.theme import is_light_theme
from pathlib import Path


class FrostedSegmentedControl(QWidget):
    """航天仪表面板风格的分段滑块。

    一块可滑动的半透明高亮遮罩指示当前选项；点击任意分段即可切换，
    切换过程带有轻微的滑动动画。用于「界面外观」与「背景适应方式」等切换。
    """

    changed = Signal(object)  # 选中的 value

    def __init__(self, options, parent=None):
        super().__init__(parent)
        self._options = [(str(label), value) for label, value in options]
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
        width = (text_w + 26) * max(1, len(self._options))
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
        light = is_light_theme()

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = 2.0

        # 金属面板轨道
        track_fill = QColor("#DDD9CC" if light else "#11181C")
        track_border = QColor("#969D94" if light else "#46545B")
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
        mask_radius = 1.0
        mask_fill = QColor("#F5F1E7" if light else "#25342D")
        mask_border = QColor("#975411" if light else "#F2A900")
        painter.setPen(QPen(mask_border, 1))
        painter.setBrush(mask_fill)
        painter.drawRoundedRect(mask_rect, mask_radius, mask_radius)
        # 琥珀色状态指示线
        painter.setPen(QPen(mask_border, 2))
        painter.drawLine(
            QPointF(mask_rect.left() + mask_radius, mask_rect.top() + 2),
            QPointF(mask_rect.right() - mask_radius, mask_rect.top() + 2),
        )

        # 文本
        base_text = QColor("#505B56" if light else "#B8C4CC")
        active_text = QColor("#975411" if light else "#F2A900")
        font = self.font()
        for i, (label, _) in enumerate(self._options):
            cell = QRectF(rect.left() + seg_w * i, rect.top(), seg_w, rect.height())
            font.setBold(i == self._index)
            painter.setFont(font)
            painter.setPen(active_text if i == self._index else base_text)
            painter.drawText(cell, Qt.AlignCenter, label)


class SettingsPage(QWidget):
    """应用设置页：语言、界面外观、自定义背景（独立页面，非标签页）。"""

    language_changed = Signal(str)
    theme_changed = Signal(str)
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
        root.setContentsMargins(24, 18, 24, 18)
        root.setSpacing(16)

        # 顶部：返回按钮 + 标题
        top_row = QHBoxLayout()
        self.back_btn = QPushButton("\u2190 " + tr("返回"))
        self.back_btn.clicked.connect(self.back_requested.emit)
        top_row.addWidget(self.back_btn)
        title = QLabel(tr("应用设置"))
        title.setStyleSheet("font-size: 20px; font-weight: bold;")
        top_row.addWidget(title)
        top_row.addStretch()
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

        # ---- 界面外观：两个按钮 ----
        theme_group = QGroupBox(tr("界面外观"))
        theme_layout = QVBoxLayout(theme_group)
        theme_hint = QLabel(tr("在深色与浅色外观之间切换。"))
        theme_hint.setWordWrap(True)
        theme_layout.addWidget(theme_hint)
        # 半透明毛玻璃分段滑块：深色 / 浅色
        self.theme_control = FrostedSegmentedControl([
            (tr("深色模式"), "dark"),
            (tr("浅色模式"), "light"),
        ])
        current_theme = self.settings.get("theme", "dark")
        self.theme_control.set_index(self.theme_control.index_of_value(current_theme), animate=False)
        self.theme_control.changed.connect(self._on_theme)
        theme_layout.addWidget(self.theme_control, 0, Qt.AlignLeft)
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

    def _on_theme(self, code):
        self.theme_changed.emit(code)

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
