"""Shared browser item drag payload and drop zone."""
import json

from PySide6.QtCore import QEasingCurve, QMimeData, QPoint, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from badata_ui.motion import FadeIn, animation_duration, motion_policy
from badata_ui.record_artwork import ArtworkIcons
from badata.i18n.i18n import tr

ITEM_MIME_TYPE = "application/x-badata-item"


def build_item_mime(data_key, item_id, text="", option_ids=None):
    """构造列表条目拖拽用的 MIME 数据（供列表与独立页面共用）。

    option_ids 用于携带“单位配置”：拖拽来源若指定了当前配置，对比页可据此
    加入该单位的特定配置（允许同一单位的不同配置并存对比）。
    """
    payload = {"data_key": data_key, "id": item_id}
    if option_ids is not None:
        payload["options"] = list(option_ids)
    mime = QMimeData()
    mime.setData(ITEM_MIME_TYPE, json.dumps(payload).encode("utf-8"))
    if text:
        mime.setText(text)
    return mime


class _ChipLayout(QHBoxLayout):
    """Keep a chip's layout slot separate from its animated position."""

    def __init__(self, parent):
        super().__init__(parent)
        self.slots = {}
        self.offsets = {}
        self.progress = 1.0

    def setGeometry(self, rect):
        # QWidgetItem.geometry() follows the button; restore its layout position
        # before Qt recomputes slots (which can short-circuit for an unchanged rect).
        self.place_chips(1.0, remember=False)
        super().setGeometry(rect)
        self.slots = {item.widget(): item.geometry().topLeft() for index in range(self.count())
                      if (item := self.itemAt(index)).widget() is not None}
        self.place_chips(self.progress)

    def place_chips(self, progress, *, remember=True):
        if remember:
            self.progress = progress
        for chip, offset in self.offsets.items():
            target = self.slots.get(chip)
            if target is not None:
                chip.move(target + QPoint(round(offset.x() * (1 - progress)),
                                          round(offset.y() * (1 - progress))))

    def finish_motion(self):
        self.place_chips(1.0)
        self.offsets.clear()


class CompareDropZone(QFrame):
    """对比页顶部的投放区域。

    接受从左侧列表拖出的单位/武器/弹药条目，把它加入当前对比页。
    当拖拽载荷类型与当前对比页不一致时，仅提示而不改变对比项。
    """

    def __init__(self, owner, parent=None, *, hint=None, remove_hint=None, artwork_record=None):
        super().__init__(parent)
        self.owner = owner
        self.artwork_record = artwork_record
        self.hint = hint
        self.remove_hint = remove_hint or tr('点击从对比中移除')
        self.setAcceptDrops(True)
        self.setFrameShape(QFrame.StyledPanel)
        self.setObjectName("CompareDropZone")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 4, 8, 4)
        self.top_row = QHBoxLayout()
        self.top_row.setSpacing(6)
        outer.addLayout(self.top_row)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.top_row.addWidget(self.label, 1)
        self.chips_container = QScrollArea()
        self.chips_container.setWidgetResizable(True)
        self.chips_container.setFrameShape(QFrame.NoFrame)
        self.chips_container.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        chips = QWidget()
        self.chips_layout = _ChipLayout(chips)
        self.chips_layout.setContentsMargins(0, 0, 0, 0)
        self.chips_layout.setSpacing(4)
        self.chips_container.setWidget(chips)
        self.top_row.addWidget(self.chips_container, 4)
        self.count_label = QLabel()
        self._message_motion = FadeIn(self.count_label)
        self._chips = {}
        self._chip_motion = QVariantAnimation(self)
        self._chip_motion.setStartValue(0.0)
        self._chip_motion.setEndValue(1.0)
        self._chip_motion.setEasingCurve(QEasingCurve.OutCubic)
        self._chip_motion.valueChanged.connect(self.chips_layout.place_chips)
        self._chip_motion.finished.connect(self.chips_layout.finish_motion)
        motion_policy.changed.connect(self._finish_chip_motion)
        self.count_label.setStyleSheet("color: #F2A900; font-weight: bold;")
        self.top_row.addWidget(self.count_label)
        self.update_hint()

    @staticmethod
    def _type_name(data_key):
        return {
            "Units": tr("单位"),
            "Weapons": tr("武器"),
            "Ammunitions": tr("弹药"),
        }.get(data_key, tr("条目"))

    @staticmethod
    def _item_name(record):
        return (record.get("__display")
                or record.get("Name") or record.get("HUDName") or f"ID:{record.get('Id')}")

    def update_hint(self):
        items = getattr(self.owner, "items", []) or []
        type_name = self._type_name(getattr(self.owner, "data_key", None))
        self.label.setText(self.hint or (tr("拖入") + type_name + tr("到此处即可加入对比")))
        self.label.setVisible(not items or self.hint is not None)
        self.chips_container.setVisible(bool(items))
        self.setMinimumHeight(0 if items else 60)
        self._restore_drop_style(bool(items))
        self.count_label.setText(tr("{count} 项").format(count=len(items)))
        self._rebuild_chips(items)
        if self.artwork_record is not None:
            for item in items:
                kind, record = self.artwork_record(item)
                if kind is not None:
                    chip = self._chips[item.get('__key', item.get('Id'))]
                    self._update_chip_artwork(chip, kind, record)

    def _update_chip_artwork(self, chip, kind, record):
        fields = ('ThumbnailFileName', 'PortraitFileName') if kind == 'unit' else ('HUDIcon',)
        references = (kind, *(record.get(field) for field in fields))
        if references == getattr(chip, '_artwork_references', None):
            return
        chip._artwork_references = references
        icons = getattr(chip, '_artwork_icons', None)
        if icons is not None:
            icons.clear()
        if not chip.icon().isNull():
            chip.setIcon(QIcon())
            self._update_chip_strip_size()
        if not any(references[1:]):
            return
        if icons is None:
            icons = chip._artwork_icons = ArtworkIcons(chip)
            chip.setIconSize(QSize(30, 16))

        def apply_icon(icon):
            if not icon.isNull() and not chip.isHidden():
                chip.setIcon(icon)
                self._update_chip_strip_size()

        icons.request(kind, record, apply_icon, size=(30, 16))

    def _restore_drop_style(self, has_items):
        self.setStyleSheet(
            'QFrame#CompareDropZone { background-color: #11181C; border: 1px '
            + ('solid #46545B' if has_items else 'dashed #27D7C4') + '; border-radius: 3px; }')

    def show_message(self, message):
        """短暂显示一条提示（例如类型不匹配或重复添加）。"""
        self.count_label.setText(message)
        self._message_motion.start()

    def add_corner_widget(self, widget):
        """在投放区顶行右侧追加一个控件（例如对比页使用引导按钮）。"""
        self.top_row.addWidget(widget)

    def _new_chip(self, key):
        chip = QPushButton(self.chips_container.widget())
        chip.setCursor(Qt.PointingHandCursor)
        chip.setStyleSheet(
            "QPushButton { background-color: #172126; color: #E8E1D2; "
            "border: 1px solid #52636B; border-radius: 9px; padding: 2px 10px; "
            "font-weight: bold; } "
            "QPushButton:hover { background-color: #25443F; border-color: #27D7C4; "
            "color: #FFFFFF; }"
        )
        chip.clicked.connect(lambda _=False, k=key: self.owner.remove_compare_item(k))
        return chip

    def _finish_chip_motion(self, _mode=None):
        self._chip_motion.stop()
        self.chips_layout.finish_motion()

    def hideEvent(self, event):
        self._finish_chip_motion()
        super().hideEvent(event)

    def _update_chip_strip_size(self):
        layout = self.chips_layout
        self.chips_container.widget().setMinimumWidth(layout.minimumSize().width())
        self.chips_container.setFixedHeight(layout.sizeHint().height()
                                            + self.chips_container.horizontalScrollBar().sizeHint().height())

    def _rebuild_chips(self, items):
        layout = self.chips_layout
        entries = [(record.get("__key", record.get("Id")), self._item_name(record)) for record in items]
        titles = [f"{self.fontMetrics().elidedText(name, Qt.ElideRight, 165)}  ✕" for _, name in entries]
        if [key for key, _ in entries] == list(self._chips) and layout.count() and all(
                self._chips[key].text() == title and self._chips[key].toolTip() == f"{name}\n{self.remove_hint}"
                for (key, name), title in zip(entries, titles)):
            self._update_chip_strip_size()
            return

        previous = {chip: chip.pos() for chip in self._chips.values()} if self.chips_container.isVisible() else {}
        self._finish_chip_motion()
        while layout.count():
            layout.takeAt(0)
        old_chips, self._chips = self._chips, {}
        added = []
        for (key, name), title in zip(entries, titles):
            chip = old_chips.pop(key, None)
            if chip is None:
                chip = self._new_chip(key)
                added.append(chip)
            self._chips[key] = chip
            chip.setText(title)
            chip.setToolTip(f"{name}\n{self.remove_hint}")
            layout.addWidget(chip)
            chip.show()
        for chip in old_chips.values():
            chip.hide()
            chip.deleteLater()
        layout.addStretch()
        self._update_chip_strip_size()
        layout.activate()
        duration = animation_duration(self.chips_container, 160, spatial=True)
        if duration:
            layout.offsets = {chip: previous[chip] - target for chip, target in layout.slots.items()
                              if chip in previous and previous[chip] != target}
            if layout.offsets:
                layout.place_chips(0.0)
                self._chip_motion.setDuration(duration)
                self._chip_motion.start()
        if self.isVisible():
            for chip in added:
                FadeIn(chip).start()

    def _accepts(self, mime):
        return mime is not None and mime.hasFormat(ITEM_MIME_TYPE)

    def dragEnterEvent(self, event):
        if self._accepts(event.mimeData()):
            try:
                payload = json.loads(bytes(event.mimeData().data(ITEM_MIME_TYPE)).decode('utf-8'))
            except (ValueError, UnicodeDecodeError):
                payload = None
            expected = getattr(self.owner, 'data_key', None)
            if isinstance(payload, dict) and (not expected or payload.get('data_key') == expected):
                self.setStyleSheet('QFrame#CompareDropZone { background-color: #25443F; '
                                   'border: 2px dashed #27D7C4; border-radius: 3px; }')
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._restore_drop_style(bool(getattr(self.owner, 'items', ())))
        super().dragLeaveEvent(event)

    def dragMoveEvent(self, event):
        if self._accepts(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        self._restore_drop_style(bool(getattr(self.owner, 'items', ())))
        mime = event.mimeData()
        if not self._accepts(mime):
            event.ignore()
            return
        try:
            payload = json.loads(bytes(mime.data(ITEM_MIME_TYPE)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            event.ignore()
            return
        if not isinstance(payload, dict):
            event.ignore()
            return
        options = self._resolve_options(payload.get("options"))
        # 无论是否成功加入都消费本次投放，避免误触发“拖出为独立页面”。
        self.owner.add_compare_item(payload.get("data_key"), payload.get("id"), options)
        event.acceptProposedAction()

    def _resolve_options(self, option_ids):
        """把拖拽载荷中的配置选项 ID 还原为选项记录。"""
        if option_ids is None:
            return None
        dm = getattr(self.owner, "dm", None)
        if dm is None:
            return None
        option_map = dm.id_maps.get("Options", {})
        return [option_map[oid] for oid in option_ids if oid in option_map]
