from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
from badata_ui.catalog.ordnance import AmmunitionDetailView, WeaponDetailView
from badata_ui.catalog.unit.page import UnitDetailView
from badata_ui.common.drag_drop import ItemDragHandle


class DetachedItemWindow(QWidget):
    """把列表中拖出的单个条目承载为一个独立页面窗口。"""

    def __init__(self, dm, data_key, record, parent=None, navigate=None, compare=None):
        super().__init__(parent, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.data_key = data_key
        self.record = record
        name = record.get("Name") or record.get("HUDName") or f"ID:{record.get('Id')}"
        self.setWindowTitle(f"{name} - BAData")
        self.resize(920, 720)
        self.setMinimumSize(520, 420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        if data_key == "Units":
            view = UnitDetailView(dm)
            view.render_unit(record)
        elif data_key == "Weapons":
            view = WeaponDetailView(dm)
            view.render_weapon(record)
        elif data_key == "Ammunitions":
            view = AmmunitionDetailView(dm)
            view.render_ammunition(record)
        else:
            view = QLabel(f"ID:{record.get('Id')}")

        # 顶部拖拽把手：可把该条目（含此页面当前选定的配置）拖到对比页加入对比。
        self.drag_handle = ItemDragHandle(
            data_key, record, self,
            options_provider=lambda v=view: getattr(v, "current_selected_options", None),
        )
        layout.addWidget(self.drag_handle)

        layout.addWidget(view, 1)

        if navigate is not None and hasattr(view, "request_navigate"):
            view.request_navigate.connect(navigate)
        if compare is not None and hasattr(view, "request_compare"):
            view.request_compare.connect(compare)
