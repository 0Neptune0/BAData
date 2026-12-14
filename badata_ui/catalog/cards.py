from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget
from badata_ui.motion import FadeIn


class WeaponAmmoCard(QFrame):
    """可折叠的武器/弹药卡片，标题栏包含可点击链接和折叠按钮，内容延迟创建"""

    def __init__(self, title_widget, content_factory, parent=None, title_color="#46545B"):
        super().__init__(parent)
        self._content_factory = content_factory
        self._content_created = False
        self._expanded = False
        self.setStyleSheet("""
            WeaponAmmoCard {
                background-color: #0D1215;
                border: 1px solid #46545B;
                border-left: 3px solid #F2A900;
                border-radius: 2px;
                margin: 2px;
                padding: 0px;
            }
            WeaponAmmoCard QLabel {
                color: #E8E1D2;
                font-size: 11px;
            }
            WeaponAmmoCard QToolButton {
                border: none;
                background: transparent;
            }
            WeaponAmmoCard QToolButton:hover {
                background-color: #25443F;
                border-radius: 2px;
            }
        """)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # 标题栏
        self.header = QFrame()
        self.header.setCursor(Qt.PointingHandCursor)
        self.header.setStyleSheet("QFrame { background-color: transparent; border-bottom: 1px solid #293338; }")
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(6, 2, 6, 2)
        header_layout.setSpacing(4)

        # 折叠按钮
        self.toggle_btn = QToolButton()
        self.toggle_btn.setArrowType(Qt.RightArrow)  # 默认折叠
        self.toggle_btn.setAutoRaise(True)
        self.toggle_btn.setFixedSize(20, 20)
        self.toggle_btn.clicked.connect(self.toggle)
        header_layout.addWidget(self.toggle_btn)

        # 标题内容
        self.title_widget = title_widget
        if isinstance(title_widget, QLabel):
            title_widget.setWordWrap(True)
            title_widget.setStyleSheet(f"color: {title_color}; font-weight: bold; font-size: 12px; letter-spacing: 1px;")
        header_layout.addWidget(title_widget, 2)

        # 右侧信息标签（数量/来源）
        self.info_label = QLabel("")
        self.info_label.setWordWrap(True)
        self.info_label.setStyleSheet("color: #87949A; font-size: 10px;")
        header_layout.addWidget(self.info_label, 1)

        outer_layout.addWidget(self.header)
        self._title_motion = FadeIn(self.title_widget)

        # 内容容器（初始为空，延迟创建）
        self.content_container = QWidget()
        content_layout = QVBoxLayout(self.content_container)
        content_layout.setContentsMargins(6, 2, 6, 6)
        content_layout.setSpacing(4)
        self.content_container.setVisible(False)
        outer_layout.addWidget(self.content_container)

        # 标题栏点击折叠，但忽略 title_widget 的点击
        self.header.mouseReleaseEvent = self._header_clicked

    def _header_clicked(self, event):
        if event.button() == Qt.LeftButton:
            if self.title_widget:
                pos = self.title_widget.mapFromParent(event.position().toPoint())
                if self.title_widget.rect().contains(pos):
                    return
            self.toggle()
        super().mouseReleaseEvent(event)

    def set_info(self, text):
        """设置右侧信息标签"""
        self.info_label.setText(text)

    def toggle(self, *, animate=True):
        """展开/收起内容"""
        self._expanded = not self._expanded
        self.content_container.setVisible(self._expanded)
        self.toggle_btn.setArrowType(Qt.DownArrow if self._expanded else Qt.RightArrow)
        if self._expanded:
            self._ensure_content()
        if animate:
            self._title_motion.start()

    def _ensure_content(self):
        """延迟创建内容"""
        if not self._content_created:
            content_widget = self._content_factory()
            self.content_container.layout().addWidget(content_widget)
            self._content_created = True

    def set_expanded(self, expanded):
        """外部控制展开/收起"""
        if expanded and not self._expanded:
            self.toggle(animate=False)
        elif not expanded and self._expanded:
            self.toggle(animate=False)
