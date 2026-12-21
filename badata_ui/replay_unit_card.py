"""Read-only current-frame unit card, separate from replay search."""
from functools import lru_cache
from html import escape
from math import isfinite

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QGroupBox, QHBoxLayout, QLabel,
                               QMenu, QPushButton, QScrollArea, QSizePolicy, QTabWidget,
                               QToolButton, QVBoxLayout, QWidget)

from badata.i18n.display_formats import replay_time
from badata.i18n.i18n import get_language, tr
from .record_artwork import RecordArtwork, REPLAY_ART_FIELD, UNIT_ART_FIELDS
from .replay_configuration_details import RecordedOption


_UNIT_ART = UNIT_ART_FIELDS
_SPOTTING_BASIS = (
    ('distance', '距离（m）'), ('optics', '观测方光学值'), ('radar', '观测方雷达倍率'),
    ('stealth', '目标隐蔽值'), ('exposure', '目标暴露倍率'), ('budget', '侦察预算'),
    ('terrain_cost', '地形总成本'), ('smoke_cost', '烟幕成本'), ('total_cost', '合计成本'),
)


def _art_key(record, fields):
    record = record or {}
    values = tuple(value if isinstance(value := record.get(field), tuple if field == REPLAY_ART_FIELD else str)
                   else '' for field in fields)
    return values if any(values) else None


def _merge_weapons(weapons):
    groups = {}
    for row in weapons:
        entry = groups.setdefault(row.weapon_id, [None, {}, {}, False])
        if not entry[0] and row.name:
            entry[0] = row.name
        entry[1][getattr(row, 'source', 'fixed_stock')] = None
        ids = getattr(row, 'ammo_ids', None)
        if ids is None:
            entry[3] = True
        else:
            for ammo_id in ids:
                if type(ammo_id) is int:
                    entry[2][ammo_id] = None
                else:
                    entry[3] = True
    return tuple((weapon_id, name, tuple(sources), tuple(ids), unknown)
                 for weapon_id, (name, sources, ids, unknown) in groups.items())


def hover_summary(unit, record, player, side, weapons):
    name = record.get('HUDName') or record.get('Name') or tr('未知单位')
    faction = tr({'blue': '蓝方', 'red': '红方'}.get(side, '未知阵营'))
    status = unit.status
    stamp = _time(status.recorded_at_ms) if status.recorded_at_ms is not None else tr('未知')
    hp = _number(status.health_points)
    ammo = (tr('记录弹药：{count} 种').format(count=len(status.ammo)) if status.ammo is not None
            else tr('记录弹药：未知'))
    cost = record.get('Cost')
    base = _number(cost) if type(cost) in (int, float) else tr('未知')
    primary = (', '.join(w.name or f'ID {w.weapon_id}' for w in weapons[:2]) if weapons else
               tr('未知') if weapons is None else tr('无武器'))
    labels = ('Recorded', 'Base cost', 'Weapons') if get_language() == 'en' else ('记录于', '基础费用', '武器')
    radar = 'Radar unknown' if get_language() == 'en' else '雷达状态未知'
    lines = [f'{name} · #{unit.net_id}', f"{faction} · {player or tr('未知玩家')}",
             f'{labels[0]} {stamp} · HP {hp} · {ammo}', f'{labels[1]} {base} · {labels[2]} {primary}', radar]
    return '<br>'.join(escape(line) for line in lines)


def _weapon_source(source):
    return tr({'fixed_stock': '已核验的原版配装', 'stock_tables': 'BAData 配置数据',
               'recorded': '单位创建记录'}.get(source, '未知来源'))


@lru_cache(maxsize=1)
def _static_summary(language, unit_id, name, player, weapons):
    header = f'{name or tr("未知单位")} · NetId {unit_id} · {player or tr("未知玩家")}'
    if weapons is None:
        weapon_text = tr('未知')
    elif not weapons:
        weapon_text = tr('无武器')
    else:
        weapon_text = ', '.join(name or f'ID {weapon_id}' for weapon_id, name, *_ in weapons)
        sources = dict.fromkeys(source for _, _, origins, *_ in weapons for source in origins)
        if sources:
            weapon_text += ' · ' + ' / '.join(map(_weapon_source, sources))
    return header, tr('武器配装：{weapons}').format(weapons=weapon_text)


def _number(value):
    return f'{value:.6g}' if value is not None and isfinite(value) else tr('未知')


def _position(value):
    return (', '.join(f'{x:.2f}' for x in value)
            if value is not None and all(x is not None and isfinite(x) for x in value) else tr('未知'))


def _ammo_name(records, ammo_id):
    if ammo_id is None:
        return tr('未知')
    record = records.get(ammo_id, {})
    name = record.get('HUDName') or record.get('Name')
    return f'{name} (ID {ammo_id})' if name else f'ID {ammo_id}'


def _time(ms):
    if ms is None:
        return tr('未知')
    return replay_time(ms)


def _observed(text, ms, source):
    return f'{text} · {_time(ms)} · {source}' if ms is not None else f'{text} · {tr("记录时间：未知")}'


class _CatalogLabel(QLabel):
    """Keep inline anchors as legible as the themed label text."""

    def __init__(self):
        super().__init__()
        self._title = ''
        self._linked = False
        self.setWordWrap(True)
        self.setOpenExternalLinks(False)

    def set_title(self, title, linked):
        if (title, linked) == (self._title, self._linked):
            return
        self._title, self._linked = title, linked
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
            if linked else Qt.TextInteractionFlag.NoTextInteraction)
        self.setTextFormat(Qt.TextFormat.RichText if linked else Qt.TextFormat.PlainText)
        self._refresh_text()

    def _refresh_text(self):
        if self._linked:
            # Qt's default anchor color need not match the stylesheet's QLabel foreground.
            color = self.palette().color(self.foregroundRole()).name()
            text = f'<a href="record" style="color: {color}; text-decoration: underline">{escape(self._title)}</a>'
        else:
            text = self._title
        if text != self.text():
            self.setText(text)

    def showEvent(self, event):
        super().showEvent(event)
        if self._linked:
            self._refresh_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange,
                            QEvent.Type.StyleChange, QEvent.Type.EnabledChange)
                and getattr(self, '_linked', False)):
            self._refresh_text()


class ReplayUnitCard(QGroupBox):
    locate_requested = Signal(int)
    follow_requested = Signal(int)
    analysis_requested = Signal(str, object, object)
    catalog_requested = Signal(str, object)  # Kind and exact catalog ID, never replay NetId.

    event_page_active_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(tr('单位详情'), parent)
        self._unit_id = self._lifetime_key = self._artwork_key = self._cursor_ms = None
        self._catalog_unit_id = self._selected_projectile = None
        self._identity_summary = ''
        self._live_details = self._allow_history = False
        self._ammo_records, self._weapon_records, self._projectiles = {}, {}, {}
        self._weapon_inputs = self._weapons_key = None
        self._weapon_widgets, self._ammo_widgets, self._projectile_widgets = {}, {}, {}
        self._weapon_expanded, self._spotting_expanded = {}, {}
        self._page_scrolls = []
        self._snapshot = self._baseline = None
        self._ammo_rows = ()
        layout = QVBoxLayout(self)
        layout.setSpacing(4)
        header = QWidget()
        head_layout = QVBoxLayout(header)
        head_layout.setContentsMargins(0, 0, 0, 0)
        head_layout.setSpacing(3)
        identity = QHBoxLayout()
        self.summary = self._label()
        self.thumbnail = RecordArtwork((72, 42))
        identity.addWidget(self.thumbnail)
        identity.addWidget(self.summary, 1)
        head_layout.addLayout(identity)
        actions = QHBoxLayout()
        self.locate_button = QPushButton(tr('定位'), self)
        self.follow_button = QPushButton(tr('跟随'), self)
        for button, signal in ((self.locate_button, self.locate_requested),
                               (self.follow_button, self.follow_requested)):
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, emit=signal.emit: emit(self._unit_id)
                                   if self._unit_id is not None else None)
            actions.addWidget(button)
        actions.addStretch()
        self.more_button = QToolButton()
        self.more_button.setText(tr('更多'))
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._more_menu = QMenu(self.more_button)
        self.copy_button = self._more_menu.addAction(tr('复制摘要'))
        self.copy_button.triggered.connect(self._copy_context)
        self.unit_link = self._more_menu.addAction(tr('查看单位资料'))
        self.unit_link.triggered.connect(lambda: self._open_catalog('unit', self._catalog_unit_id))
        self.more_button.setMenu(self._more_menu)
        actions.addWidget(self.more_button)
        head_layout.addLayout(actions)
        shortcuts = QHBoxLayout()
        shortcuts.setSpacing(3)
        self._actions = {}
        for action, zh, en, hint, english in (
            ('unit', '档案', 'Profile', '查看单位资料', 'Open unit profile'),
            ('compare', '对比', 'Compare', '将配置加入单位对比', 'Add this configuration to comparison'),
            ('battle', '模拟', 'Simulate', '带入模拟战斗，不启动计算', 'Add to battle setup without running'),
            ('range', '射程', 'Range', '查看已核实武器与弹药的资料射程', 'Show ranges for identified weapon and ammunition pairs'),
        ):
            button = QToolButton()
            button.setText(en if get_language() == 'en' else zh)
            button.setToolTip(english if get_language() == 'en' else hint)
            button.setAccessibleName(button.toolTip())
            button.setSizePolicy(QSizePolicy.Policy.MinimumExpanding, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda _=False, key=action: self._quick_action(key))
            self._actions[action] = button
            shortcuts.addWidget(button)
        head_layout.addLayout(shortcuts)
        extra = QHBoxLayout()
        self.engagement = QPushButton('Engagement' if get_language() == 'en' else '交战分析', autoDefault=False)
        self.engagement.clicked.connect(lambda: self.analysis_requested.emit('engagement', None, None))
        self.to_deck = QPushButton('To deck' if get_language() == 'en' else '带入卡组', autoDefault=False)
        self.to_deck.clicked.connect(lambda: self._quick_action('deck'))
        extra.addWidget(self.engagement)
        extra.addWidget(self.to_deck)
        head_layout.addLayout(extra)
        layout.addWidget(header)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.tabBar().setExpanding(True)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.tabs, 1)

        self.detail_summary = self._label()
        self._context_host, self._context_layout = self._block()
        self._links_host, self._links_layout = self._block()
        self._configuration_host, self._configuration_list = self._block()
        self._configuration_key = None
        self._configuration_note = self._label()
        self.baseline_button = QPushButton(tr('以此刻为基线'))
        self.baseline_button.setAutoDefault(False)
        self.baseline_button.clicked.connect(self._toggle_baseline)
        self.baseline_text = self._label()
        self._weapon_baseline_text = self._label()
        self._links_empty = self._label(tr('当前没有可确认的关联单位。'))
        self._overview_page = self._add_tab('概览', self.detail_summary, self._context_host,
            self.baseline_text, self._heading('实录配置'), self._configuration_note,
            self._configuration_host, self._heading('关联'), self._links_empty, self._links_host)

        self.loadout_note = self._label()
        self.ammo_filter = QComboBox()
        for label, key in (('全部武器和弹药', 'all'), ('有记录', 'observed'), ('已录制发射', 'fired'),
                           ('有剩余估计', 'estimated'), ('在飞弹体', 'airborne')):
            self.ammo_filter.addItem(tr(label), key)
        self.ammo_filter.currentIndexChanged.connect(self._render_weapons)
        self.ammo_count = self._label()
        self.proof = QToolButton()
        self.proof.setText(tr('查看估计依据'))
        self.proof.setCheckable(True)
        self.proof_text = self._label()
        self.proof_text.hide()
        self.proof.toggled.connect(lambda checked: self.proof_text.setVisible(checked and self.proof.isEnabled()))
        self._weapon_host, self._weapon_list = self._block()
        self._weapon_empty = self._label()
        self._weapons_page = self._add_tab('武器', self.ammo_filter, self.ammo_count, self.loadout_note,
                                          self.baseline_button, self._weapon_baseline_text,
                                          self.proof, self.proof_text, self._weapon_empty, self._weapon_host)

        self._spotting_key = None
        self._spotting_cards = {}
        self._spotting_sections = {}
        self._spotting_empty = self._label(tr('当前筛选下无可估算的关系。'))
        self._spotting_status = self._label()
        self._spotting_header = self._heading('侦察计算')
        self._spotting_filter = QComboBox()
        for label, key in (('全部方向', 'all'), ('本单位 → 其他单位', 'outgoing'),
                           ('其他单位 → 本单位', 'incoming')):
            self._spotting_filter.addItem(tr(label), key)
        self._spotting_filter.currentIndexChanged.connect(self._render_spotting)
        self._spotting_count = self._label()
        self._spotting_rows, self._spotting_list = self._block()
        self._spotting_page = self._add_tab('回放单位视野', self._spotting_header, self._spotting_filter,
                                            self._spotting_count, self._spotting_rows, self._spotting_status)
        self.set_spotting()

        self._history_widget = self._links_widget = self._context_widget = None
        self._events_host, self._events_layout = self._block()
        self._events_empty = self._label(tr('没有该单位生命周期内可确认的事件。'))
        self._events_page = self._add_tab('事件', self._events_empty, self._events_host)
        self.tabs.currentChanged.connect(lambda _: self.event_page_active_changed.emit(self.event_page_active()))
        self.clear()

    @staticmethod
    def _block():
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        return content, layout

    def _quick_action(self, action):
        if not self._live_details or self._catalog_unit_id is None:
            return
        if action == 'unit':
            self._open_catalog('unit', self._catalog_unit_id)
        elif action == 'range':
            from .replay_unit_actions import show_ranges
            pairs = [dict(weapon=self._weapon_records[wid], ammo=self._ammo_records[aid])
                     for wid, _, _, ids, _ in self._weapon_inputs or () if wid in self._weapon_records
                     for aid in ids if aid in self._ammo_records]
            show_ranges(self, self._identity_summary, pairs)
        else:
            self.analysis_requested.emit(action, self._catalog_unit_id, self._recorded_options)

    def open_spotting_tool(self, *, evidence: bool):
        self.tabs.setCurrentWidget(self._spotting_page)
        self._spotting_page.verticalScrollBar().setValue(0)
        for i in range(self._spotting_list.count()):
            card = self._spotting_list.itemAt(i).widget()
            if card.isHidden():
                continue
            toggle = card.findChild(QToolButton)
            if toggle is not None:
                toggle.setChecked(evidence)
                toggle.setFocus()
                self._spotting_page.ensureWidgetVisible(toggle)
                if evidence:
                    self._spotting_page.ensureWidgetVisible(card)
                return

    def _open_catalog(self, kind, record_id):
        records = {'weapon': self._weapon_records, 'ammo': self._ammo_records}
        if type(record_id) is int and (record_id == self._catalog_unit_id if kind == 'unit'
                                       else record_id in records.get(kind, {})):
            self.catalog_requested.emit(kind, record_id)

    def _hud_row(self, kind, record_id, title, record):
        row = QWidget()
        body = QVBoxLayout(row)
        body.setContentsMargins(0, 1, 0, 3)
        header = QHBoxLayout()
        icon = RecordArtwork((48, 26))
        header.addWidget(icon)
        label = _CatalogLabel()
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        label.linkActivated.connect(lambda _href: self._open_catalog(kind, record_id))
        header.addWidget(label, 1)
        body.addLayout(header)
        self._update_hud_header(icon, label, kind, title, record)
        return row, body, icon, label

    @staticmethod
    def _update_hud_header(icon, label, kind, title, record):
        key = (record or {}).get('HUDIcon')
        if not isinstance(key, str) or not key.strip():
            key = None
        if key != getattr(icon, '_replay_hud_key', None):
            icon._replay_hud_key = key
            icon.set_record(kind, {'HUDIcon': key} if key else None)
        # Add soft wrap points to long catalog tokens without abbreviating the label.
        title = ' '.join('\u200b'.join(word[i:i + 12] for i in range(0, len(word), 12))
                         for word in title.split(' '))
        label.set_title(title, linked=record is not None)

    def _add_tab(self, title, *widgets):
        page = QScrollArea()
        page.setAccessibleName(tr(title))
        page.setWidgetResizable(True)
        page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page.setFrameShape(QFrame.Shape.NoFrame)
        page.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        content, layout = self._block()
        content.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.setContentsMargins(4, 4, 4, 4)
        for widget in widgets:
            layout.addWidget(widget)
        layout.addStretch(1)
        page.setWidget(content)
        self.tabs.addTab(page, tr(title))
        self._page_scrolls.append(page)
        return page

    def _set_embedded(self, attr, layout, widget):
        previous = getattr(self, attr)
        if previous is widget:
            return
        if previous is not None:
            layout.removeWidget(previous)
            previous.hide()
            previous.setParent(None)
        setattr(self, attr, widget)
        if widget is not None:
            layout.addWidget(widget)
            widget.show()

    def set_context_widget(self, widget):
        self._set_embedded('_context_widget', self._context_layout, widget)

    def set_history_widget(self, widget):
        self._set_embedded('_history_widget', self._events_layout, widget)
        self._sync_events()

    def _sync_events(self):
        available = self._history_widget is not None and (self._live_details or self._allow_history)
        if self._history_widget is not None:
            self._history_widget.setVisible(available)
        self._events_empty.setVisible(not available)

    def event_page_active(self):
        return self.tabs.currentWidget() is self._events_page

    def set_links_widget(self, widget):
        self._set_embedded('_links_widget', self._links_layout, widget)
        self._links_empty.setVisible(widget is None)

    def set_spotting(self, outgoing=(), incoming=(), *, available=False, partial=False,
                     evidence=None, thumbnail_records=None, stage=None, source=None, budget_end_ms=None,
                     sample_ms=None):
        """Display estimates, not contacts recorded in the replay.

        Each row is (net_id, display_name, first_ms, last_ms) for the selected unit.
        Evidence is keyed by (incoming, net_id); unit catalog records by net_id.
        Supply the model's actual sample_ms, not the playback position.
        """
        evidence, thumbnail_records = evidence or {}, thumbnail_records or {}
        rows = tuple(tuple((net_id, name, first, last,
                            tuple(getattr(evidence.get((bool(direction), net_id)), field, None)
                                  for field, _ in _SPOTTING_BASIS),
                            bool(getattr(evidence.get((bool(direction), net_id)), 'radar_conditional', False)),
                            _art_key(thumbnail_records.get(net_id), _UNIT_ART),
                            getattr(evidence.get((bool(direction), net_id)), 'candidate_reason', None))
                           for net_id, name, first, last in contacts)
                     for direction, contacts in enumerate((outgoing, incoming))) if available else ((), ())
        key = (get_language(), bool(available), rows)
        context = partial, stage, source, budget_end_ms
        header = tr('侦察计算 · 采样 {time}').format(time=_time(sample_ms)) if sample_ms is not None else tr('侦察计算')
        if self._spotting_header.text() != header:
            self._spotting_header.setText(header)
        if key == self._spotting_key and context == getattr(self, '_spotting_context', None):
            return
        self._spotting_key = key
        self._spotting_context = context
        stage_text = {
            'replay_unverified': '回放版本未核实，不能套用原版侦察规则。',
            'freedom_unsupported': '尚未核实 Freedom Arrow 的侦察输入与规则。',
            'unsupported_inputs': '缺少可用的会话流、单位历史、阵营或时间覆盖。',
            'catalog_unavailable': '未找到经过核实的原版侦察数据。',
            'terrain_unavailable': '未找到经过核实的地形采样数据。',
            'buildings_unavailable': '该地图缺少经过核实的建筑视线代理。',
            'partial_geometry': '缺少经核实的建筑视线数据；建筑可能挡住视线。',
            'smoke_unavailable': '烟幕估算输入不可用。',
            'exposure_unavailable': '单位暴露估算输入不可用。',
            'timeline_unavailable': '无法生成侦察估算时间线。',
            'sample_unavailable': '当前位置没有可用的估算采样。',
            'unit_unavailable': '该单位当前不满足身份或估算输入要求。',
            'outside_frame': '所选单位不在当前回放画面中。',
        }.get(stage)
        provenance = {
            'verified_stock': '估算依据：已核实的原版回放与本机资源。',
            'verified_fa_catalog': '候选依据：已核实的 Freedom Arrow 单位目录及可用的地图遮挡数据。',
            'freedom': '回放来源：Freedom Arrow。',
            'unverified': '回放来源：版本未核实。',
        }.get(source)
        notes = [tr(line) for line in (stage_text, provenance) if line]
        if budget_end_ms is not None:
            notes.append(tr('已达计算上限；估算截至 {time}，之后未知。').format(time=_time(budget_end_ms)))
        self._spotting_header.setToolTip('\n'.join(notes))
        self._spotting_status.setText('' if available else tr(stage_text or '当前位置没有可用的估算采样。'))
        self._spotting_status.setVisible(not available)
        if source == 'verified_fa_catalog':
            self._spotting_status.setToolTip(tr(
                'Freedom Arrow 侦察使用匹配版本的传感器、隐蔽值和地图数据计算，不是实录发现。'))
        else:
            self._spotting_status.setToolTip(tr(
                '估算受支持的地面、直升机与固定翼单位之间的关系。每 1 秒采样，'
                '地对地候选半径 1500 m，涉及航空单位时为 6000 m。'
                '按回放离地高度近似固定翼高度档，使用回放根位置作为固定翼视线端点，采用保守的雷达倍率。'
                '固定翼目标不计地形衰减和烟幕代价，仍检查建筑碰撞体代理。'
                '无法确定的输入保留为未知。侦察反馈只影响后续采样。') + '\n' + tr(
                '地形候选只说明地形采样未挡住视线，不能排除建筑遮挡，也不计入侦察估算。'))
        self._render_spotting()

    def _render_spotting(self, *_):
        if self._spotting_key is None:
            return
        _, available, rows = self._spotting_key
        mode = self._spotting_filter.currentData()
        total = sum(map(len, rows))
        shown = 0
        active = {(i, row[0]) for i, contacts in enumerate(rows) for row in contacts}
        for key in self._spotting_cards.keys() - active:
            card, art, *_ = self._spotting_cards.pop(key)
            art.set_record('unit', None)
            self._spotting_list.removeWidget(card)
            card.hide()
            card.deleteLater()
        order = []
        for i, (direction, title, contacts) in enumerate(zip(('outgoing', 'incoming'),
                                                ('本单位 → 其他单位', '其他单位 → 本单位'), rows)):
            visible = mode in ('all', direction)
            heading = self._spotting_sections.get(i)
            if heading is None:
                heading = self._spotting_sections[i] = self._label()
                font = heading.font()
                font.setBold(True)
                heading.setFont(font)
            heading.setText(tr(title))
            order.append((heading, bool(contacts) and visible))
            shown += len(contacts) if visible else 0
            for net_id, name, first_ms, last_ms, basis, radar_conditional, art_key, candidate_reason in contacts:
                key = i, net_id
                if key not in self._spotting_cards:
                    card = QWidget()
                    layout = QHBoxLayout(card)
                    layout.setContentsMargins(0, 1, 0, 1)
                    art = RecordArtwork((46, 25))
                    layout.addWidget(art, 0, Qt.AlignTop)
                    body = QVBoxLayout()
                    body.setSpacing(2)
                    layout.addLayout(body, 1)
                    label = self._label()
                    label.setTextFormat(Qt.PlainText)
                    body.addWidget(label)
                    toggle = QToolButton()
                    toggle.setCheckable(True)
                    toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                    toggle.setArrowType(Qt.ArrowType.RightArrow)
                    body.addWidget(toggle, 0, Qt.AlignLeft)
                    details = self._label()
                    details.setTextFormat(Qt.PlainText)
                    expanded = self._spotting_expanded.get(key, False)
                    toggle.setChecked(expanded)
                    toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
                    details.setVisible(expanded)
                    body.addWidget(details)
                    toggle.toggled.connect(details.setVisible)
                    toggle.toggled.connect(lambda expanded, key=key: self._spotting_expanded.__setitem__(key, expanded))
                    toggle.toggled.connect(lambda expanded, button=toggle: button.setArrowType(
                        Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow))
                    self._spotting_cards[key] = card, art, label, toggle, details, None
                card, art, label, toggle, details, previous_art = self._spotting_cards[key]
                if art_key != previous_art:
                    art.set_record('unit', dict(zip(_UNIT_ART, art_key)) if art_key else None)
                    self._spotting_cards[key] = card, art, label, toggle, details, art_key
                title = tr('{name} · NetId {id}').format(name=name or tr('未知单位'), id=net_id)
                distance = basis[0]
                distance_text = (f'{distance:.2f} m' if distance is not None and isfinite(distance)
                                 and distance >= 0 else tr('未知'))
                text = f'{title}\n{_time(first_ms)}–{_time(last_ms)} · {distance_text}'
                if label.text() != text:
                    label.setText(text)
                toggle.setText(tr('依据'))
                toggle.setAccessibleName(f"{tr('依据')} · {title}")
                budget, required = basis[5], basis[8]
                valid = all(v is not None and isfinite(v) and v >= 0 for v in (distance, budget, required))
                if valid and required >= distance and budget >= required - distance:
                    limit = budget - (required - distance)
                    current, maximum = f'{distance:.2f}', f'{limit:.2f}'
                    op = '≈' if current == maximum else ('<' if distance < limit else '>')
                    lines = [f"{tr('回放视野距离比较')}：{maximum} m",
                             f"{tr('回放视野当前距离')}：{current} m {op} {maximum} m"]
                else:
                    lines = [f"{tr('回放视野距离比较')}：{tr('未知')}", f"{tr('回放视野当前距离')}：{distance_text}"]
                if candidate_reason == 'fa_catalog_only':
                    lines.append(tr('Freedom Arrow 目录候选：通过目录和可用地图数据筛选，不代表实录发现。'))
                    lines.append(tr('飞行高度按离地高度分档；配装缺失时可能采用目录默认值。'))
                    if basis[4] is not None:
                        lines.append(tr('暴露倍率结合发射记录与上一采样的发现判定估算，不是实录发现。'))
                    else:
                        lines.append(tr('未计入开火暴露。'))
                    if radar_conditional:
                        lines.append(tr('此外，仅在雷达开启时满足估算条件。'))
                elif candidate_reason:
                    lines.append(tr('地形候选：地形未挡住视线，但建筑遮挡未知。') if candidate_reason == 'building_los_unknown'
                                 else tr('地形候选：输入不完整，无法判断是否发现目标。'))
                    if radar_conditional:
                        lines.append(tr('此外，仅在雷达开启时满足估算条件。'))
                elif radar_conditional:
                    lines.append(tr('雷达条件项：仅开启雷达时满足估算条件；不是实录发现。'))
                else:
                    lines.append(tr('完整模型估算：满足估算条件；不是实录发现。'))
                text = '\n'.join(lines)
                if details.text() != text:
                    details.setText(text)
                order.append((card, visible))
        self._spotting_empty.setText(tr('当前筛选下无可估算的关系。'))
        order.append((self._spotting_empty, available and not shown))
        for index, (widget, visible) in enumerate(order):
            if self._spotting_list.indexOf(widget) != index:
                self._spotting_list.removeWidget(widget)
                self._spotting_list.insertWidget(index, widget)
            widget.setVisible(visible)
        self._spotting_count.setText(tr('显示 {shown}/{total} 条').format(shown=shown, total=total)
                                     if available else '')

    @staticmethod
    def _clear_cards(layout):
        while layout.count():
            row = layout.takeAt(0).widget()
            row.hide()
            row.deleteLater()

    def set_expanded(self, expanded):
        """Compatibility shim: the four pages no longer collapse."""

    @classmethod
    def _heading(cls, text):
        label = cls._label(tr(text))
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        return label

    @staticmethod
    def _label(text=''):
        label = QLabel(text)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        return label

    def _show_recorded_configuration(self, option_ids, option_source, details):
        ids = None if option_ids is None else tuple(option_ids)
        key = get_language(), ids, option_source, details
        if key == self._configuration_key:
            return
        self._configuration_key = key
        layout = self._configuration_list
        while layout.count():
            layout.takeAt(0).widget().deleteLater()
        if ids is None:
            self._configuration_note.setText(tr('没有可核实的实录配置。'))
            return
        source = tr({'creation': '单位创建记录', 'replay_details': '回放对局详情'}.get(option_source, '未知来源'))
        note = tr('明确记录为空') if not ids else tr('选项来自回放；效果仅为原版资料说明。')
        self._configuration_note.setText(f'{source} · {note}')
        if not ids:
            return
        rows = details if details is not None else tuple(RecordedOption(i) for i in ids)
        last_slot = object()
        for row in rows:
            if row.slot_id != last_slot:
                last_slot = row.slot_id
                heading = (f'{row.slot_name} · ID {row.slot_id}' if row.slot_id is not None
                           else tr('未核实槽位'))
                layout.addWidget(self._label(heading))
            card = QFrame()
            card.setObjectName('ReplayRecordedOption')
            card.setStyleSheet('QFrame#ReplayRecordedOption { background: #0A0F12; border: 1px solid #333; border-radius: 6px; }'
                               'QFrame#ReplayRecordedOption QLabel { color: #f2f2f2; }')
            body = QVBoxLayout(card)
            body.setSpacing(3)
            title = self._label(f'{row.name} · ID {row.option_id}' if row.name else f'ID {row.option_id}')
            font = title.font()
            font.setBold(True)
            title.setFont(font)
            body.addWidget(title)
            for label, value in row.effects:
                body.addWidget(self._label(f'{tr(label)}：{value}'))
            layout.addWidget(card)

    def clear_projectile_selection(self):
        self._select_projectile(None)

    def clear(self):
        self.clear_projectile_selection()
        self.set_unit(None)

    def set_unit(self, unit, *, name='', player='', loadout=(), projectiles=(), ammo_records=None, weapons=None,
                 ammo_loading=False, ammo_error='', option_ids=None, option_source=None, configuration_details=None,
                 state=None, following=False, locatable=None, selected_id=None,
                 unit_record=None, side=None, cursor_ms=None, lifetime_key=None, allow_history=False,
                 catalog_unit_id=None, weapon_records=None, ammo_hud_multipliers=None, allow_spotting=False):
        # Only the caller's replay-matched original table may supply these factors.
        self._ammo_hud_multipliers = ammo_hud_multipliers or {}
        unit_id = unit.net_id if unit is not None else selected_id
        live_details = unit is not None and state is None
        lifetime_changed = (unit_id, lifetime_key) != (self._unit_id, self._lifetime_key)
        if lifetime_changed:
            self._identity_summary = ''
            self._catalog_unit_id = None
            self._baseline = None
            self._selected_projectile = None
            self._projectiles = {}
            self._weapons_key = None
            self._weapon_expanded.clear()
            self._spotting_expanded.clear()
            # A reused NetId must not inherit the previous lifetime's open rows.
            self._clear_cards(self._weapon_list)
            self._weapon_widgets.clear()
            self._ammo_widgets.clear()
            self._projectile_widgets.clear()
            self.proof.setChecked(False)
            for page in self._page_scrolls:
                page.verticalScrollBar().setValue(0)
        # The dialog refreshes the current estimate after set_unit. Keep same-life evidence widgets
        # alive through ordinary cursor updates, including out-of-frame estimates.
        if lifetime_changed or (not live_details and not allow_spotting):
            self.set_spotting()
        self._lifetime_key = lifetime_key
        self._cursor_ms = cursor_ms
        self._snapshot = None
        self._live_details, self._allow_history = live_details, allow_history
        self._sync_events()
        artwork = (_art_key(unit_record, _UNIT_ART) if unit_record is not None or live_details
                   else None if lifetime_changed else self._artwork_key)
        if artwork != self._artwork_key:
            self._artwork_key = artwork
            self.thumbnail.set_record('unit', dict(zip(_UNIT_ART, artwork))
                                      if artwork is not None else None)
        self.copy_button.setEnabled(unit_id is not None)
        actionable = unit is not None and state is None and (locatable is None or locatable)
        self.locate_button.setEnabled(actionable)
        self.follow_button.setEnabled(actionable and not following)
        self.follow_button.setText(tr('跟随中') if following else tr('跟随'))
        self.more_button.setEnabled(unit_id is not None)
        self._unit_id = unit_id
        if ammo_records is not None or live_details or lifetime_changed:
            self._ammo_records = ammo_records or {}
        self._weapon_records = weapon_records or {}
        if unit_record is not None or live_details:
            self._catalog_unit_id = catalog_unit_id if type(catalog_unit_id) is int and unit_record is not None else None
        self.unit_link.setVisible(self._catalog_unit_id is not None)
        self._recorded_options = option_ids if live_details else None
        self.engagement.setEnabled(unit_id is not None)
        verified = live_details and self._catalog_unit_id is not None and self._recorded_options is not None
        self.to_deck.setEnabled(verified)
        self.to_deck.setToolTip('' if verified else ('Verified loadout required' if get_language() == 'en'
                                                     else '需要可核实的实录配置'))
        for button in self._actions.values():
            button.setEnabled(live_details and self._catalog_unit_id is not None)
        weapon_key = None
        detail = ''
        self._observed_ammo = self._observed_ammo_time = None
        self._observed_ammo_source = ''
        loadout = tuple(loadout)
        if unit is None or state is not None:
            status = {
                'outside_frame': '当前不在画面',
                'no_record': '该单位在此时间没有已核实的记录。',
                'unavailable': '单位详情暂不可用。',
            }.get(state, '请选择单位；选择不会移动镜头。')
            summary = tr(status)
            if unit_id is not None:
                identity = self._identity_summary or (f'{name} · NetId {unit_id}' if name else f'NetId {unit_id}')
                summary = f'{identity}\n{summary}'
            detail = summary
            loadout = projectiles = ()
        else:
            weapon_key = None if weapons is None else _merge_weapons(weapons)
            header, weapon_line = _static_summary(get_language(), unit_id, name, player, weapon_key)
            status = unit.status
            source = tr({'checkpoint': '检查点快照', 'creation': '单位创建记录'}.get(status.source, '未知来源'))
            side_label = tr({'blue': '蓝方', 'red': '红方'}.get(side, '未知阵营'))
            hp_value = tr('最近记录的生命值：{points}').format(points=_number(status.health_points))
            hp = _observed(hp_value, status.recorded_at_ms, source) if status.health_points is not None else hp_value
            recorded = None if status.ammo is None else dict(status.ammo)
            if recorded is None:
                ammo_summary = tr('记录弹药：未知')
            else:
                ammo_summary = _observed(tr('记录弹药：{count} 种').format(count=len(recorded)),
                                         status.recorded_at_ms, source)
            self._identity_summary = f'{header} · {side_label}'
            summary = '\n'.join((self._identity_summary, hp_value))
            position = tr('当前帧单位坐标：{position}').format(position=_position(unit.position))
            if cursor_ms is not None:
                position += ' · ' + tr('回放位置：{time}').format(time=_time(cursor_ms))
            detail = '\n'.join((position, hp, ammo_summary, weapon_line))
            if (status.source in ('checkpoint', 'creation') and status.recorded_at_ms is not None
                    and (status.health_points is not None or bool(recorded))):
                self._snapshot = (status.source, status.recorded_at_ms, status.health_points, recorded)
            self._observed_ammo = recorded
            self._observed_ammo_time = status.recorded_at_ms if recorded is not None else None
            self._observed_ammo_source = source
        if summary != self.summary.text():
            self.summary.setText(summary)
        if detail != self.detail_summary.text():
            self.detail_summary.setText(detail)
        self._show_recorded_configuration(option_ids if live_details else None, option_source,
                                          configuration_details if live_details else None)
        self._ammo_rows = loadout if not ammo_loading and not ammo_error else ()
        self._weapon_inputs = weapon_key
        self.loadout_note.setText(detail if not live_details else tr('正在加载弹药索引…') if ammo_loading
                                  else tr('无法读取弹药索引。') if ammo_error
                                  else tr('库存记录与剩余估计不可混用。'))
        self.loadout_note.setToolTip(ammo_error)
        sources = {getattr(row, 'initial_source', None) for row in self._ammo_rows}
        proof = [tr('库存值保留游戏内部计数。仅在原版弹药表与回放匹配且换算因子已核实时，另显示 HUD 发数（内部计数 × HUDMultiplier）。'),
                 tr('已录制发射数是事件计数，不作 HUD 换算；换算后的剩余发数仍是估计。'),
                 tr('估计剩余 = 初始数量 − 截至回放位置的录制发射数；不计补给或漏记发射，不等同于当前库存。'),
                 tr('初始数量未知或录制发射数超过初始数量时，不显示剩余估计。')]
        proof.extend(self._source_label(key) for key in sorted(sources - {None}))
        self.proof_text.setText('\n'.join(proof))
        has_proof = bool(self._ammo_rows) or any(
            self._hud_rounds(ammo_id, observed=count) for ammo_id, count in (self._observed_ammo or {}).items())
        self.proof.setEnabled(has_proof)
        self.proof_text.setVisible(has_proof and self.proof.isChecked())
        self._update_baseline()
        self.update_projectiles(projectiles)

    @staticmethod
    def _source_label(source):
        return tr({'recorded': '初始数量来源：单位创建记录',
                   'fixed_stock': '初始数量来源：固定配装估计（用户确认的原版数据）',
                   'stock_tables': '初始数量来源：BAData 配置数据估计',
                   'freedom_tables': '初始数量来源：按 BAData Freedom Arrow 配置数据估算'}.get(source, '初始数量来源：未知'))

    def _hud_rounds(self, ammo_id, *, initial=None, observed=None, estimated=None):
        factor = self._ammo_hud_multipliers.get(ammo_id)
        if type(factor) is not int or factor <= 0:
            return ''
        fields = []
        for key, value in (('初始：{rounds}', initial), ('记录库存：{rounds}', observed),
                           ('估计剩余：{rounds}', estimated)):
            if type(value) is int and value >= 0:
                fields.append(tr(key).format(rounds=value * factor))
        return tr('HUD 发数（×{factor}）：{fields}').format(factor=factor, fields=' · '.join(fields)) if fields else ''

    def _render_weapons(self, *_):
        mode = self.ammo_filter.currentData()
        indexed = {row.ammo_id: row for row in self._ammo_rows}
        observed = self._observed_ammo or {}
        weapons = self._weapon_inputs
        owners = {}
        for weapon_id, _, _, ids, _ in weapons or ():
            for ammo_id in ids:
                owners.setdefault(ammo_id, []).append(weapon_id)
        airborne = {}
        for key, projectile in self._projectiles.items():
            airborne.setdefault(projectile.ammo_id, []).append(key)
        ammo_ids = sorted(indexed.keys() | observed.keys() | owners.keys() | airborne.keys(),
                          key=lambda value: (value is None, value or 0))
        groups = {weapon_id: [] for weapon_id, *_ in weapons or ()}
        for ammo_id in ammo_ids:
            candidates = owners.get(ammo_id, ())
            # Ammo records are lifetime-wide. A shared ID must not make its counts
            # appear to belong to each weapon; display the evidence once separately.
            owner = candidates[0] if len(candidates) == 1 else None
            groups.setdefault(owner, []).append(ammo_id)
        catalog = tuple((ammo_id, _ammo_name(self._ammo_records, ammo_id), ammo_id in self._ammo_records,
                         self._ammo_records.get(ammo_id, {}).get('HUDIcon'), self._ammo_hud_multipliers.get(ammo_id))
                        for ammo_id in ammo_ids)
        weapon_catalog = tuple((wid, self._weapon_records.get(wid)) for wid in groups if wid is not None)
        key = (get_language(), mode, weapons, weapon_catalog, self._ammo_rows, self._observed_ammo,
               self._observed_ammo_time, self._observed_ammo_source, catalog, tuple(self._projectiles.keys()),
               tuple((key, row.ammo_id) for key, row in self._projectiles.items()))
        if key == self._weapons_key:
            return
        self._weapons_key = key
        active_ammo = {(owner, ammo_id) for owner, ids in groups.items() for ammo_id in ids}
        active_projectiles = {(owner, ammo_id, key) for owner, ammo_id in active_ammo for key in airborne.get(ammo_id, ())}
        self._prune(self._projectile_widgets, active_projectiles)
        self._prune(self._ammo_widgets, active_ammo)
        self._prune(self._weapon_widgets, groups)
        titles = {}
        for weapon_id, name, _, _, _ in weapons or ():
            record = self._weapon_records.get(weapon_id) or {}
            titles[weapon_id] = name or record.get('HUDName') or record.get('Name') or f'ID {weapon_id}'
        metadata = {weapon_id: (sources, ids, unknown) for weapon_id, _, sources, ids, unknown in weapons or ()}
        shown = 0
        for index, (weapon_id, ids) in enumerate(groups.items()):
            record = self._weapon_records.get(weapon_id)
            title = titles.get(weapon_id, tr('共用或未归属的弹药'))
            if weapon_id not in self._weapon_widgets:
                row, body, art, heading = self._hud_row('weapon', weapon_id, title, record)
                note = self._label()
                body.addWidget(note)
                branch, branch_layout = self._block()
                branch_layout.setContentsMargins(12, 0, 0, 0)
                toggle = self._disclosure(tr('弹药与在飞弹体'), branch, ('weapon', weapon_id))
                body.addWidget(toggle, 0, Qt.AlignmentFlag.AlignLeft)
                body.addWidget(branch)
                self._weapon_widgets[weapon_id] = row, art, heading, note, toggle, branch_layout
            row, art, heading, note, toggle, branch_layout = self._weapon_widgets[weapon_id]
            self._place(self._weapon_list, index, row)
            self._update_hud_header(art, heading, 'weapon', title, record)
            sources, linked, partial = metadata.get(weapon_id, ((), (), False))
            notes = [' / '.join(map(_weapon_source, sources))] if sources else []
            if partial:
                notes.append(tr('部分关联弹药未知') if linked else tr('武器关联弹药未知'))
            elif weapon_id is not None and not linked:
                notes.append(tr('无关联弹药'))
            shared = [_ammo_name(self._ammo_records, ammo_id) for ammo_id in linked if len(owners[ammo_id]) > 1]
            if shared:
                notes.append(tr('共用弹药：{ammo}').format(ammo=', '.join(shared)))
            complete = weapon_id is not None and not partial and not shared
            if weapon_id is not None:
                observations = [observed.get(ammo_id) for ammo_id in ids]
                indexed_rows = [indexed.get(ammo_id) for ammo_id in ids]
                notes.append(' · '.join(tr(pattern).format(value=self._group_total(values, complete))
                    for pattern, values in (
                        ('记录库存：{value}', observations),
                        ('已录制发射数：{value}', [row.recorded_shots if row is not None else None for row in indexed_rows]),
                        ('估计剩余：{value}', [row.estimated_remaining if row is not None else None for row in indexed_rows]),
                    )))
            # An unassigned projectile might belong to this weapon; do not claim an exact count.
            unresolved_flights = any(airborne.get(ammo_id) for ammo_id in groups.get(None, ()))
            flights_attributed = weapon_id is None or complete and (not linked or not unresolved_flights)
            flight_count = str(sum(len(airborne.get(ammo_id, ())) for ammo_id in ids)) if flights_attributed else '—'
            notes.append(tr('可确认的在飞弹体：{count}').format(count=flight_count))
            self._set_text(note, '\n'.join(notes))
            note.setVisible(bool(notes))
            group_visible = mode == 'all'
            child_visible = False
            for child_index, ammo_id in enumerate(ids):
                stock = observed.get(ammo_id)
                ammo = indexed.get(ammo_id)
                initial = ammo.initial if ammo else None
                shots = ammo.recorded_shots if ammo else None
                remaining = ammo.estimated_remaining if ammo else None
                flights = airborne.get(ammo_id, ())
                visible = (mode == 'all' or mode == 'observed' and ammo_id in observed
                           or mode == 'fired' and shots is not None and shots > 0
                           or mode == 'estimated' and remaining is not None
                           or mode == 'airborne' and bool(flights))
                child_visible |= visible
                self._render_ammo_row((weapon_id, ammo_id), branch_layout, child_index, visible,
                                      stock, initial, shots, remaining, getattr(ammo, 'initial_source', None),
                                      flights, owners.get(ammo_id, ()), titles)
            toggle.setVisible(child_visible)
            row.setVisible(group_visible or child_visible)
            if weapon_id is not None and (group_visible or child_visible):
                shown += 1
        if weapons is None:
            count = tr('武器配装未知')
        elif not groups:
            count = tr('无武器')
        else:
            count = tr('显示 {shown} / {total} 件武器').format(shown=shown, total=len(weapons))
        self._set_text(self.ammo_count, count)
        self._weapon_empty.setText(tr('当前筛选下没有匹配的武器或弹药。'))
        self._weapon_empty.setVisible(mode != 'all' and not any(not entry[0].isHidden()
                                                               for entry in self._weapon_widgets.values()))

    @staticmethod
    def _group_total(values, complete):
        return str(sum(values)) if complete and values and all(type(value) is int and value >= 0 for value in values) else '—'

    @staticmethod
    def _set_text(label, text):
        if text != label.text():
            label.setText(text)

    @staticmethod
    def _prune(widgets, active):
        for key in widgets.keys() - set(active):
            row = widgets.pop(key)[0]
            row.hide()
            row.deleteLater()

    @staticmethod
    def _place(layout, index, widget):
        if layout.indexOf(widget) != index:
            layout.removeWidget(widget)
            layout.insertWidget(index, widget)

    def _disclosure(self, label, target, key, default=False):
        toggle = QToolButton()
        toggle.setText(label)
        toggle.setCheckable(True)
        toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

        def apply(opened):
            target.setVisible(opened)
            toggle.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)

        expanded = self._weapon_expanded.get(key, default)
        toggle.setChecked(expanded)
        apply(expanded)
        toggle.toggled.connect(apply)
        toggle.toggled.connect(lambda opened: self._weapon_expanded.__setitem__(key, opened))
        return toggle

    def _render_ammo_row(self, key, layout, index, visible, stock, initial, shots, remaining, source,
                         flights, candidates, titles):
        _, ammo_id = key
        record = self._ammo_records.get(ammo_id)
        title = _ammo_name(self._ammo_records, ammo_id)
        if key not in self._ammo_widgets:
            row, body, art, heading = self._hud_row('ammo', ammo_id, title, record)
            values = self._label()
            body.addWidget(values)
            air, air_layout = self._block()
            air_layout.setContentsMargins(10, 0, 0, 0)
            air_toggle = self._disclosure(tr('在飞弹体'), air, ('air', key), True)
            body.addWidget(air_toggle, 0, Qt.AlignmentFlag.AlignLeft)
            body.addWidget(air)
            self._ammo_widgets[key] = row, art, heading, values, air_toggle, air_layout
        row, art, heading, values, air_toggle, air_layout = self._ammo_widgets[key]
        self._place(layout, index, row)
        self._update_hud_header(art, heading, 'ammo', title, record)
        inventory = _number(stock)
        observed = self._observed_ammo
        if observed is not None and ammo_id is not None and ammo_id not in observed:
            inventory = tr('未记录该弹药')
        observation = tr('记录库存：{value}').format(value=inventory)
        if observed is not None and ammo_id in observed:
            observation = _observed(observation, self._observed_ammo_time, self._observed_ammo_source)
        text = []
        if len(candidates) > 1:
            text.append(tr('已关联武器：{weapons}').format(weapons=', '.join(titles[wid] for wid in candidates)))
        text.extend((observation,
                     tr('初始库存计数：{value}').format(value=_number(initial)) + ' · ' + self._source_label(source),
                     tr('已录制发射数：{value}').format(value=_number(shots)),
                     tr('估计剩余：{value}').format(value=_number(remaining))))
        hud = self._hud_rounds(ammo_id, initial=initial, observed=stock, estimated=remaining)
        if hud:
            text.append(hud)
        self._set_text(values, '\n'.join(text))
        air_toggle.setText(tr('可确认的在飞弹体：{count}').format(count=len(flights)))
        air_toggle.setVisible(bool(flights))
        for idx, projectile in enumerate(flights):
            entry = (*key, projectile)
            if entry not in self._projectile_widgets:
                detail = self._label()
                toggle = QToolButton()
                toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                toggle.setText(f'NetId {projectile[0]}')
                toggle.setCheckable(True)
                toggle.clicked.connect(lambda checked, projectile=projectile:
                                       self._select_projectile(projectile if checked else None))
                container, column = self._block()
                column.addWidget(toggle, 0, Qt.AlignmentFlag.AlignLeft)
                column.addWidget(detail)
                self._projectile_widgets[entry] = container, toggle, detail
            self._place(air_layout, idx, self._projectile_widgets[entry][0])
        row.setVisible(visible)

    def _toggle_baseline(self):
        self._baseline = self._snapshot if self._baseline is None and self._lifetime_key is not None else None
        self._update_baseline()

    def _update_baseline(self):
        base, current = self._baseline, self._snapshot
        self.baseline_button.setEnabled(base is not None or (self._lifetime_key is not None and current is not None))
        self.baseline_button.setText(tr('清除基线') if base is not None else tr('以此刻为基线'))
        if base is None:
            for label in (self.baseline_text, self._weapon_baseline_text):
                label.clear()
                label.hide()
            return
        lines = [tr('固定记录基线：{time}').format(time=_time(base[1]))]
        differences = []
        if current is not None and current[0] == base[0] and current[1] != base[1]:
            _, _, hp, ammo = current
            _, _, base_hp, base_ammo = base
            if hp is not None and base_hp is not None and isfinite(hp) and isfinite(base_hp):
                differences.append(tr('生命值：{delta}').format(delta=f'{hp - base_hp:+.6g}'))
            if ammo is not None and base_ammo is not None:
                for key in sorted(ammo.keys() & base_ammo.keys()):
                    differences.append(f'{_ammo_name(self._ammo_records, key)}: {ammo[key] - base_ammo[key]:+d}')
        if differences:
            lines.append(tr('当前记录 {time} − 固定基线：').format(time=_time(current[1])))
            lines.extend(differences)
        else:
            lines.append(tr('没有可对照的同来源独立记录。'))
        text = '\n'.join(lines)
        for label in (self.baseline_text, self._weapon_baseline_text):
            self._set_text(label, text)
            label.show()

    def _copy_context(self):
        if self._unit_id is None:
            return
        sections = [f'NetId {self._unit_id}']
        if self._cursor_ms is not None:
            sections.append(tr('回放位置：{time}').format(time=_time(self._cursor_ms)))
        sections.extend((self.summary.text(), self.detail_summary.text(), self.baseline_text.text()))
        if self._observed_ammo is not None:
            inventory = ', '.join(f'{_ammo_name(self._ammo_records, key)} × {n}'
                                  for key, n in sorted(self._observed_ammo.items()))
            sections.append(_observed(tr('最近记录的弹药：{entries}').format(entries=inventory or tr('无记录条目')),
                                      self._observed_ammo_time, self._observed_ammo_source))
        if self._ammo_rows:
            sections.append(tr('弹药 / 初始库存计数 / 已录制发射数 / 估计剩余'))
            for row in self._ammo_rows:
                sections.append(' / '.join((_ammo_name(self._ammo_records, row.ammo_id), _number(row.initial),
                                            _number(row.recorded_shots), _number(row.estimated_remaining),
                                            self._source_label(getattr(row, 'initial_source', None)))))
        indexed = {row.ammo_id: row for row in self._ammo_rows}
        observed = self._observed_ammo or {}
        hud_lines = []
        for ammo_id in sorted(indexed.keys() | observed.keys()):
            row = indexed.get(ammo_id)
            hud = self._hud_rounds(ammo_id, initial=row.initial if row else None,
                                   observed=observed.get(ammo_id),
                                   estimated=row.estimated_remaining if row else None)
            if hud:
                hud_lines.append(f'{_ammo_name(self._ammo_records, ammo_id)} · {hud}')
        sections.extend(hud_lines)
        if self._ammo_rows or hud_lines:
            sections.append(self.proof_text.text())
        if (projectile := self._projectiles.get(self._selected_projectile)) is not None:
            sections.extend((f'NetId {projectile.net_id} · {_ammo_name(self._ammo_records, projectile.ammo_id)}',
                             self._projectile_detail(projectile)))
        QApplication.clipboard().setText('\n'.join(section for section in sections if section))

    def update_projectiles(self, projectiles):
        # The scene only supplies a source token while the original shooter lifetime is active.
        rows = {(row.net_id, row.instance_id, row.source_instance_id): row for row in projectiles
                if self._unit_id is not None and getattr(row, 'source_net_id', None) == self._unit_id
                and getattr(row, 'source_instance_id', None) is not None}
        self._projectiles = dict(sorted(rows.items()))
        self._render_weapons()
        self._refresh_projectile_details()

    def _select_projectile(self, key):
        self._selected_projectile = key
        self._refresh_projectile_details()

    def _refresh_projectile_details(self):
        for (_, _, key), (_, toggle, label) in self._projectile_widgets.items():
            selected = key == self._selected_projectile
            toggle.setChecked(selected)
            toggle.setArrowType(Qt.ArrowType.DownArrow if selected else Qt.ArrowType.RightArrow)
            label.setVisible(selected)
            if selected:
                self._set_text(label, self._projectile_detail(self._projectiles[key]))

    @staticmethod
    def _projectile_detail(row):
        target = row.target_net_id
        if target is not None:
            aim = tr('记录目标：NetId {id}').format(id=target)
        else:
            aim = tr('记录地面瞄准：{position}').format(position=_position(row.ground_aim))
        speed = row.observed_speed
        speed_text = (tr('{value} 游戏单位/秒').format(value=_number(speed))
                      if speed is not None and isfinite(speed) else tr('未知'))
        return '\n'.join((aim, tr('记录弹体坐标：{position}').format(position=_position(row.observed_position)),
                          tr('弹体采样时间：{time} ms').format(time=_number(row.observed_time_ms))
                          if row.observed_time_ms is not None else tr('弹体采样时间：未知'),
                          tr('采样速度：{speed}').format(speed=speed_text)))
