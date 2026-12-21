from PySide6.QtCore import QEvent, QMimeData, QTimer, Qt, Signal
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget
from badata.i18n.i18n import get_language, tr
from badata_ui.motion import FadeIn


class DockTabButton(QPushButton):
    def mousePressEvent(self, event):
        self._origin = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isDown() and (event.position().toPoint() - self._origin).manhattanLength() >= QApplication.startDragDistance():
            self.setDown(False)
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData('application/x-badata-tab', b'1')
            drag.setMimeData(mime)
            drag.exec(Qt.MoveAction)
            drag.deleteLater()
        else:
            super().mouseMoveEvent(event)


class FloatingTabWindow(QWidget):
    """承载被拖出标签栏页面的独立非模态窗口，关闭时把页面归还到原标签栏。"""

    def __init__(self, owner, page, label, restore_index, pos=None, parent=None, *, workspace_size=None):
        super().__init__(parent, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.owner = owner
        self.page = page
        self.label = label
        self.restore_index = restore_index
        self._restoring = False
        self.setWindowTitle(label)
        # 样式跟随全局主题（深色/浅色），不再固定使用深色样式。
        page.setParent(self)
        page.show()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.dock = dock = DockTabButton(owner.dock_text(), self)
        dock.clicked.connect(self.close)
        layout.addWidget(dock, 0, Qt.AlignLeft)
        layout.addWidget(page)
        if workspace_size is None:
            hint = page.sizeHint()
            self.resize(max(480, hint.width()), max(360, hint.height()))
            if pos is not None:
                self.move(pos)
        else:
            screen = QApplication.screenAt(pos) if pos is not None else None
            bounds = (screen or parent.screen()).availableGeometry().adjusted(8, 36, -8, -8)
            self.resize(min(bounds.width(), max(840, workspace_size.width())),
                        min(bounds.height(), max(560, workspace_size.height())))
            if pos is not None:
                self.move(max(bounds.left(), min(pos.x(), bounds.right() - self.width())),
                          max(bounds.top(), min(pos.y(), bounds.bottom() - self.height())))

    def closeEvent(self, event):
        # 关闭前先把页面归还到源标签栏（窗口设了 WA_DeleteOnClose）。
        if not self._restoring:
            self._restoring = True
            owner = self.owner
            if owner is not None:
                try:
                    owner._restore_detached_page(self.page, self.label, self.restore_index)
                except RuntimeError:
                    pass
        super().closeEvent(event)


class DetachableTabWidget(QTabWidget):
    """可拖动重排、并支持把标签页拖出为独立窗口的标签容器。

    - 标签页可在标签栏内拖动改变相对位置（setMovable）。
    - 把标签页拖出标签栏范围后松开，会生成一个非模态独立窗口承载该页面，不阻塞源窗口。
    - 关闭独立窗口时，页面回到原来的位置。
    - 页面带上 detach_pinned 属性即为常驻页，不允许拖出。
    """

    page_detaching = Signal(object)
    page_detached = Signal(object)
    page_restored = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMovable(True)
        self._press_page = None
        self._press_index = -1
        self._floating_windows = {}
        self._press_point = None
        bar = self.tabBar()
        self._tab_marker = QWidget(bar)
        self._tab_marker.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._tab_marker.setStyleSheet('background: transparent; border: 2px solid palette(highlight);')
        self._tab_marker.hide()
        self._tab_marker_motion = FadeIn(self._tab_marker)
        self._float_marker = QLabel(tr('松开以打开独立窗口'), self)
        self._float_marker.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._float_marker.setStyleSheet('background: palette(window); color: palette(window-text); border: 2px solid palette(highlight); padding: 6px;')
        self._float_marker.hide()
        bar.setMouseTracking(True)
        bar.setAcceptDrops(True)
        bar.installEventFilter(self)

    def dock_text(self):
        if self.tabBar().isHidden():
            return 'Return to workspace' if get_language() == 'en' else '移回工作区'
        return tr('拖回标签栏 / 点击归位')

    def retranslate_ui(self):
        self._float_marker.setText(tr('松开以打开独立窗口'))
        for window in self._floating_windows.values():
            window.dock.setText(self.dock_text())

    def _floating_drag_window(self, event):
        source = event.source()
        if not isinstance(source, DockTabButton):
            return None
        window = source.window()
        return window if isinstance(window, FloatingTabWindow) and window.owner is self else None

    @staticmethod
    def _is_pinned(page):
        return bool(getattr(page, "detach_pinned", False))

    def eventFilter(self, obj, event):
        if obj is self.tabBar():
            etype = event.type()
            if etype in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
                window = self._floating_drag_window(event)
                if window is not None:
                    point = event.position().toPoint()
                    if etype == QEvent.Drop:
                        index = obj.tabAt(point)
                        if index < 0:
                            index = self.count()
                        elif point.x() >= obj.tabRect(index).center().x():
                            index += 1
                        if self.count() and getattr(self.widget(self.count() - 1), 'is_add_tab', False):
                            index = min(index, self.count() - 1)
                        window.restore_index = index
                        self._clear_tab_preview()
                        QTimer.singleShot(0, window, window.close)
                    else:
                        self._preview_tab_drop(point)
                    event.acceptProposedAction()
                    return True
            elif etype == QEvent.DragLeave:
                self._clear_tab_preview()
            elif etype == QEvent.Type.MouseButtonPress and event.button() == Qt.LeftButton:
                self._press_index = self.tabBar().tabAt(event.position().toPoint())
                self._press_page = self.widget(self._press_index) if self._press_index >= 0 else None
                self._press_point = event.position().toPoint()
            elif etype == QEvent.MouseMove and self._press_page is not None and event.buttons() & Qt.LeftButton:
                point = event.position().toPoint()
                if (point - self._press_point).manhattanLength() >= QApplication.startDragDistance():
                    self._preview_tab_drop(point)
            elif etype in (QEvent.Hide, QEvent.UngrabMouse):
                self._clear_tab_preview()
            elif etype == QEvent.Type.MouseButtonRelease and self._press_page is not None:
                page = self._press_page
                restore_index = self._press_index
                dragged = (event.position().toPoint() - self._press_point).manhattanLength() >= QApplication.startDragDistance()
                self._clear_tab_preview()
                # 留一点容差，避免拖动重排时轻微越界就误判为拖出。
                bar_rect = self.tabBar().rect().adjusted(-6, -6, 6, 6)
                inside = bar_rect.contains(event.position().toPoint())
                if dragged and not inside and not self._is_pinned(page):
                    drop_pos = event.globalPosition().toPoint()
                    # 延迟到标签栏处理完本次释放（重排）后再拖出，避免内部状态冲突。
                    QTimer.singleShot(0, self, lambda: self._detach_page(page, restore_index, drop_pos))
                elif dragged and inside:
                    QTimer.singleShot(0, self, lambda: self._emphasize_tab(page))
        return super().eventFilter(obj, event)

    def _clear_tab_preview(self):
        self._press_page = self._press_point = None
        self._press_index = -1
        self._tab_marker.hide()
        self._float_marker.hide()

    def _preview_tab_drop(self, point):
        bar = self.tabBar()
        inside = bar.rect().adjusted(-6, -6, 6, 6).contains(point)
        self._float_marker.setVisible(not inside and not self._is_pinned(self._press_page))
        if self._float_marker.isVisible():
            self._float_marker.adjustSize()
            self._float_marker.move(8, bar.geometry().bottom() + 6)
            self._float_marker.raise_()
        index = bar.tabAt(point) if inside else -1
        if index < 0 and inside and self._press_page is None and self.count():
            index = self.count() - 1
        self._tab_marker.setVisible(index >= 0)
        if index >= 0:
            rect = bar.tabRect(index)
            fixed_end = getattr(self.widget(index), 'is_add_tab', False)
            rect.setLeft(rect.left() if fixed_end or point.x() < rect.center().x() else rect.right() - 2)
            rect.setWidth(3)
            self._tab_marker.setGeometry(rect)
            self._tab_marker.raise_()

    def _detach_page(self, page, restore_index, drop_pos=None):
        current = self.indexOf(page)
        if current < 0:
            return
        label = self.tabText(current)
        self.page_detaching.emit(page)
        self.removeTab(current)
        window = FloatingTabWindow(self, page, label, restore_index,
                                   pos=drop_pos, parent=self.window(),
                                   workspace_size=self.size() if self.tabBar().isHidden() else None)
        key = id(page)
        self._floating_windows[key] = window

        def forget(*_):
            if self._floating_windows.get(key) is window:
                self._floating_windows.pop(key, None)

        window.destroyed.connect(forget)
        window.show()
        self.page_detached.emit(page)

    def _restore_detached_page(self, page, label, restore_index):
        self._floating_windows.pop(id(page), None)
        if restore_index < 0:
            restore_index = self.count()
        restore_index = max(0, min(restore_index, self.count()))
        page.setParent(self)
        index = self.insertTab(restore_index, page, label)
        self.setCurrentIndex(index)
        self._emphasize_tab(page)
        self.page_restored.emit(page)

    def _emphasize_tab(self, page):
        index = self.indexOf(page)
        if index < 0 or self._press_page is not None:
            return
        self._tab_marker.setGeometry(self.tabBar().tabRect(index).adjusted(1, 1, -1, -1))
        self._tab_marker.show()
        self._tab_marker.raise_()
        self._tab_marker_motion.start()
        QTimer.singleShot(260, self._tab_marker, lambda: self._tab_marker.hide() if self._press_page is None else None)

    def detached_pages(self):
        """当前悬浮在独立窗口中的页面列表。"""
        pages = []
        for window in list(self._floating_windows.values()):
            try:
                if window is not None:
                    pages.append(window.page)
            except RuntimeError:
                continue
        return pages

    def close_floating_windows(self):
        """关闭全部悬浮窗口并丢弃其中的页面（用于整体重建图表区域时）。"""
        for window in list(self._floating_windows.values()):
            try:
                window._restoring = True  # 跳过“归还页面”逻辑，页面随窗口一起销毁
                window.hide()
                window.deleteLater()
            except RuntimeError:
                continue
        self._floating_windows.clear()
