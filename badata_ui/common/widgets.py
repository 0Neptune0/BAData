from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget
from badata_ui.layout_motion import RevealArea
from badata_ui.motion import FadeIn


class ClickableFrame(QFrame):
    """可点击的 QFrame，发出 clicked 信号"""
    clicked = Signal(QFrame)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self)
        super().mousePressEvent(event)


class ClickableLabel(QLabel):
    """可点击的 QLabel，类似超链接"""
    clicked = Signal()

    def __init__(self, text="", parent=None, color="#C43D2F"):
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"color: {color}; font-weight: bold;")
        font = QFont()
        font.setUnderline(True)
        self.setFont(font)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class CollapsibleSectionWidget(QFrame):
    """自定义可折叠分组控件：标题栏 + 内容区，右上角三角形箭头折叠/展开"""

    def __init__(self, title, content_widget, parent=None):
        super().__init__(parent)
        self.setStyleSheet("""
            CollapsibleSectionWidget {
                background-color: #0D1215;
                border: 1px solid #46545B;
                border-left: 3px solid #27D7C4;
                border-radius: 2px;
                margin-top: 8px;
            }
            CollapsibleSectionWidget QLabel {
                color: #E8E1D2;
                font-weight: bold;
                font-size: 14px;
                background: transparent;
            }
            CollapsibleSectionWidget QToolButton {
                border: none;
                background: transparent;
            }
            CollapsibleSectionWidget QToolButton:hover {
                background-color: #25443F;
            }
        """)

        self._content = content_widget
        self._expanded = True

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # 标题栏（可点击区域）
        self.header = QFrame()
        self.header.setCursor(Qt.PointingHandCursor)
        self.header.setStyleSheet(
            "QFrame { background-color: #172126; border-bottom: 2px solid #27D7C4;"
            " border-radius: 0px; }"
        )
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(8, 6, 8, 6)
        header_layout.setSpacing(8)

        self.title_label = QLabel(title)
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(
            "color: #F2A900; font-weight: bold; font-size: 14px;"
            " letter-spacing: 1px;"
        )
        header_layout.addWidget(self.title_label, 1)
        self._title_motion = FadeIn(self.title_label)

        # 右上角三角形箭头按钮
        self.toggle_btn = QToolButton()
        self.toggle_btn.setArrowType(Qt.DownArrow)
        self.toggle_btn.setAutoRaise(True)
        self.toggle_btn.setFixedSize(28, 28)
        self.toggle_btn.clicked.connect(self.toggle)
        header_layout.addWidget(self.toggle_btn)

        outer_layout.addWidget(self.header)

        # 内容区
        self.content_container = QWidget()
        content_layout = QVBoxLayout(self.content_container)
        content_layout.setContentsMargins(8, 8, 8, 8)
        content_layout.setSpacing(6)
        content_layout.addWidget(content_widget)
        self._reveal = RevealArea(self.content_container)
        outer_layout.addWidget(self._reveal)
        self.toggle_btn.setAccessibleName(title)

        # 让整个标题栏可点击切换
        self.header.mouseReleaseEvent = self._header_clicked

    def _header_clicked(self, event):
        if event.button() == Qt.LeftButton:
            self.toggle()
        super().mouseReleaseEvent(event)

    def toggle(self):
        self.set_expanded(not self._expanded)
        self._title_motion.start()

    def set_expanded(self, expanded):
        self._expanded = expanded
        self._reveal.set_expanded(expanded, self.toggle_btn)
        self.toggle_btn.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)


class CompactCollapsibleSection(QFrame):
    """紧凑可折叠分组：用于子级数据（如武器详情、弹药详情）折叠"""

    def __init__(self, title, content_widget, parent=None, title_color="#00aa88", clickable_title=None):
        super().__init__(parent)
        self.setStyleSheet("""
            CompactCollapsibleSection {
                background-color: #0D1215;
                border: 1px solid #344149;
                border-left: 2px solid #6D7650;
                border-radius: 2px;
            }
            CompactCollapsibleSection QLabel {
                color: #E8E1D2;
                font-weight: bold;
                font-size: 11px;
            }
            CompactCollapsibleSection QToolButton {
                border: none;
                background: transparent;
            }
            CompactCollapsibleSection QToolButton:hover {
                background-color: #25443F;
            }
        """)

        self._content = content_widget
        self._expanded = True

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # 标题栏（可点击区域）
        self.header = QFrame()
        self.header.setCursor(Qt.PointingHandCursor)
        self.header.setStyleSheet(
            "QFrame { background-color: #11181C; border-bottom: 1px solid #6D7650; }"
        )
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(16, 2, 8, 2)  # 左侧缩进
        header_layout.setSpacing(4)

        # 标题文本（可能是普通 QLabel 或可点击的 ClickableLabel）
        if clickable_title is not None:
            self.title_label = clickable_title
        else:
            self.title_label = QLabel(title)
        self.title_label.setStyleSheet(
            "color: #27D7C4; font-weight: bold; font-size: 11px;"
            " letter-spacing: 1px;"
        )
        header_layout.addWidget(self.title_label)
        header_layout.addStretch()

        # 右上角三角形箭头按钮 - 更小
        self.toggle_btn = QToolButton()
        self.toggle_btn.setArrowType(Qt.DownArrow)
        self.toggle_btn.setAutoRaise(True)
        self.toggle_btn.setFixedSize(20, 20)
        self.toggle_btn.clicked.connect(self.toggle)
        self.toggle_btn.setStyleSheet(
            "QToolButton { font-size: 10px; color: #F2A900; border: none;"
            " background: transparent; }"
        )
        header_layout.addWidget(self.toggle_btn)

        outer_layout.addWidget(self.header)

        # 内容区
        self.content_container = QWidget()
        content_layout = QVBoxLayout(self.content_container)
        content_layout.setContentsMargins(20, 2, 8, 2)  # 进一步缩进
        content_layout.setSpacing(2)
        content_layout.addWidget(content_widget)
        self._reveal = RevealArea(self.content_container)
        outer_layout.addWidget(self._reveal)
        self.toggle_btn.setAccessibleName(title)

        self.header.mouseReleaseEvent = self._header_clicked

    def _header_clicked(self, event):
        if event.button() == Qt.LeftButton:
            self.toggle()
        super().mouseReleaseEvent(event)

    def toggle(self):
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded):
        self._expanded = expanded
        self._reveal.set_expanded(expanded, self.toggle_btn)
        self.toggle_btn.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
