"""Replay library, serial background imports and playback navigation."""
import sqlite3
from pathlib import Path

from PySide6.QtCore import QThreadPool, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QTextEdit)

from badata.analytics.store import Store
from badata.replay.source_identity import stamp
from badata_ui.replay_bridge import ReplayBinding, ReplayBridge
from badata_ui.chart_toolbar import ChartToolFlow
from badata_ui.theme import orbit_colors
from badata_ui.common.base_page import BasePage
from badata_ui.common.static_copy import combo_captions, header_captions, refresh_static, static_text, tab_captions
from badata_ui.common.tasks import TaskSlot
from .audit import AuditPage
from .career import CareerPage
from .import_worker import Events, Import, text
from .match import MatchPage
from .review import ReviewPage


class _AnalyticsView:
    PAGE_SIZE = 50

    def __init__(self, host, replay=None):
        # A failed library open must not leave a partially constructed child on the shell.
        super().__init__(host if isinstance(self, QDialog) else None)
        self.setWindowTitle(text('回放数据分析中心', 'Replay analytics'))
        self.resize(1230, 820)
        self.host, self._player = host, replay
        self.navigation = ReplayBridge(lambda: self.replay, self._activate_player, self._unavailable)
        self._disposed = False
        self.store = Store()
        self.data = {}
        self._rows = {}
        self._verified = {}
        self._selected = []
        self._page = 0
        self._matches = []
        self._current_digest = None
        self._imports = TaskSlot(self)
        self._errors = []
        self._requested = None
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        heading = QHBoxLayout()
        layout.addLayout(heading)
        caption = static_text(QLabel(), ('数据分析', 'Analytics'))
        caption.setProperty('orbit', 'title')
        heading.addWidget(caption)
        self.title = QLabel()
        self.title.setProperty('orbit', 'meta')
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        heading.addWidget(self.title, 1)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        library = QWidget()
        self._tab_captions = [('回放资料库', 'Library')]
        self.tabs.addTab(library, text(*self._tab_captions[0]))
        body = QVBoxLayout(library)
        actions = ChartToolFlow()
        body.addLayout(actions)

        def button(row, name, callback):
            b = static_text(QPushButton(), name)
            b.setAutoDefault(False)
            b.clicked.connect(lambda: callback())
            row.addWidget(b)
            return b

        button(heading, ('跨局热力图', 'Match heatmaps'), self.show_heatmap)
        button(actions, ('导入回放', 'Import'), self.pick).setProperty('orbit', 'primary')
        button(actions, ('导入目录', 'Import folder'), self.folder)
        button(actions, ('监控目录', 'Watch folder'), self.watch)
        self.watching = QCheckBox(text('自动扫描', 'Auto scan'))
        actions.addWidget(self.watching)
        self.watching.setChecked(bool(self.store.get('watch_enabled', False)))
        self.watching.toggled.connect(lambda value: self.store.put('watch_enabled', value))
        self.watching.setToolTip(self.store.get('watch_path', ''))
        button(actions, ('重新分析', 'Rebuild'), self.rebuild)
        button(actions, ('取消任务', 'Cancel job'), self.cancel)
        button(actions, ('查看导入错误', 'Import errors'), self.errors)
        strip = QFrame()
        strip.setProperty('orbit', 'strip')
        body.addWidget(strip)
        filters = ChartToolFlow(strip)
        filters.setContentsMargins(6, 5, 6, 5)
        self.query = QLineEdit(clearButtonEnabled=True)
        self.query.setMinimumWidth(244)
        self.query.setPlaceholderText(text('文件名 / 地图 / 日期 / 版本 / 标签 / 分组', 'File / map / date / version / tag / group'))
        self.favorites = QCheckBox(text('只看收藏', 'Favorites'))
        filters.addWidget(self.query)
        self.facets = {}
        self._facet_captions = {'map': ('全部地图', 'All maps'), 'version': ('全部版本', 'All versions'),
                                'group': ('全部分组', 'All groups'), 'tags': ('全部标签', 'All tags')}
        for key, label in self._facet_captions.items():
            combo = QComboBox()
            combo.addItem(text(*label))
            combo.setMinimumContentsLength(8)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMaximumWidth(160)
            combo.currentIndexChanged.connect(self.filter)
            self.facets[key] = combo
            filters.addWidget(combo)
        filters.addWidget(self.favorites)
        button(filters, ('重置筛选', 'Reset filters'), self.reset_filters)
        self.table = QTableWidget(0, 9)
        self._library_headers = (
            ('收藏','Star'), ('回放','Replay'), ('地图','Map'), ('日期','Date'), ('版本','Version'),
            ('时长','Duration'), ('分组','Group'), ('标签','Tags'), ('备注','Note'))
        header_captions(self.table, self._library_headers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.setSortIndicatorShown(True)
        header.sortIndicatorChanged.connect(self.filter)
        self.table.setColumnWidth(0, 55)
        self.table.setColumnWidth(1, 240)
        self.table.horizontalHeader().setStretchLastSection(True)
        body.addWidget(self.table, 1)
        panel = QFrame()
        panel.setProperty('orbit', 'panel')
        body.addWidget(panel)
        preview = QHBoxLayout(panel)
        self.thumbnail = QLabel()
        self.thumbnail.setFixedSize(180, 100)
        self.thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.addWidget(self.thumbnail)
        stack = QVBoxLayout()
        preview.addLayout(stack, 1)
        self.details = QLabel()
        self.details.setProperty('orbit', 'key')
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        stack.addWidget(self.details, 1)
        tools = ChartToolFlow()
        stack.addLayout(tools)
        self.report_button = button(tools, ('查看战报', 'Match report'), lambda: self.tabs.setCurrentIndex(1))
        self.report_button.setProperty('orbit', 'primary')
        self.replay_button = button(tools, ('打开回放', 'Open replay'), lambda: self.seek(0))
        self.edit_button = button(tools, ('编辑资料', 'Edit metadata'), self.edit)
        self.remove_button = button(tools, ('从资料库移除', 'Remove from library'), self.remove)
        pager = QHBoxLayout()
        body.addLayout(pager)
        self.clear_button = button(pager, ('清空选择', 'Clear selection'), self.clear_selection)
        pager.addStretch()
        self.prev = button(pager, ('上一页', 'Previous'), lambda: self.show_page(self._page - 1))
        self.counter = QLabel()
        self.counter.setProperty('orbit', 'mono')
        pager.addWidget(self.counter)
        self.next = button(pager, ('下一页', 'Next'), lambda: self.show_page(self._page + 1))
        self.status = QLabel()
        self.status.setProperty('orbit', 'meta')
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.pages = []
        for cls, label in ((MatchPage, ('单场分析','Match')),
                           (ReviewPage, ('复盘工作台','Review')), (AuditPage, ('玩家核查','Player audit')),
                           (CareerPage, ('跨局统计','Across matches'))):
            page = cls(self)
            self.pages.append(page)
            self._tab_captions.append(label)
            self.tabs.addTab(page, text(*label))
        self.table.itemSelectionChanged.connect(self.selection)
        self.table.cellDoubleClicked.connect(self.open_match)
        self.query.textChanged.connect(self.filter)
        self.favorites.toggled.connect(self.filter)
        self.tabs.currentChanged.connect(self.refresh_page)
        self.scan_timer = QTimer(self, interval=60000)
        self.scan_timer.timeout.connect(self.scan)
        self.scan_timer.start()
        self.seek_timer = QTimer(self, interval=150)
        self.seek_timer.timeout.connect(self.finish_seek)
        self.reload()

    def show_heatmap(self):
        career = self.pages[-1]
        self.tabs.setCurrentWidget(career)
        career.tabs.setCurrentWidget(career.heatmap)

    def retranslate_ui(self):
        self.setWindowTitle(text('回放数据分析中心', 'Replay analytics'))
        refresh_static(self)
        self.watching.setText(text('自动扫描', 'Auto scan'))
        self.favorites.setText(text('只看收藏', 'Favorites'))
        self.query.setPlaceholderText(text('文件名 / 地图 / 日期 / 版本 / 标签 / 分组', 'File / map / date / version / tag / group'))
        for key, combo in self.facets.items():
            combo_captions(combo, (self._facet_captions[key],))
        tab_captions(self.tabs, self._tab_captions)
        header_captions(self.table, self._library_headers)
        self.update_selection()
        self.preview()

    def selected(self):
        return [self._rows[d] for d in self._selected]

    def open_match(self, row, column):
        digest = self.table.item(row, column).data(Qt.ItemDataRole.UserRole)
        self._selected = [digest] + [d for d in self._selected if d != digest]
        self.show_page(self._page)
        self.tabs.setCurrentIndex(1)

    def clear_selection(self):
        self._selected.clear()
        self.show_page(self._page)

    def reset_filters(self):
        for widget in (self.query, self.favorites, *self.facets.values()):
            widget.blockSignals(True)
        self.query.clear()
        self.favorites.setChecked(False)
        for combo in self.facets.values():
            combo.setCurrentIndex(0)
        for widget in (self.query, self.favorites, *self.facets.values()):
            widget.blockSignals(False)
        self.filter()

    @staticmethod
    def values(row, key):
        value = str(row.get(key) or '')
        if key == 'tags':
            return [tag.strip() for tag in value.replace('，', ',').replace(';', ',').split(',') if tag.strip()]
        return [value] if value else []

    def reload(self, focus=None, *, rebuilt=False):
        rows = self.store.rows()
        self._rows = {row['digest']: row for row in rows}
        if rebuilt:
            self._current_digest = None
            for page in self.pages:
                if isinstance(page, CareerPage):
                    page.invalidate()
        for key, combo in self.facets.items():
            old, label = combo.currentText(), combo.itemText(0)
            active = combo.currentIndex() > 0
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(label)
            combo.addItems(sorted({v for r in rows for v in self.values(r, key)}, key=str.casefold))
            if active:
                combo.setCurrentIndex(max(0, combo.findText(old)))
            combo.blockSignals(False)
        self.filter(page=self._page, focus=focus)

    def filter(self, *_, page=0, focus=None):
        terms = self.query.text().casefold().split()
        facets = [(k, c.currentText()) for k, c in self.facets.items() if c.currentIndex() > 0]
        self._matches = []
        for digest, row in self._rows.items():
            if self.favorites.isChecked() and not row.get('favorite'):
                continue
            if any(v not in self.values(row, k) for k, v in facets):
                continue
            if terms:
                haystack = ' '.join(str(v) for v in row.values() if v is not None).casefold()
                if not all(term in haystack for term in terms):
                    continue
            self._matches.append(digest)
        header = self.table.horizontalHeader()
        col = header.sortIndicatorSection()
        if col >= 0:
            key = ('favorite', 'path', 'map', 'date', 'version', 'duration_ms', 'group', 'tags', 'note')[col]
            def sort_value(digest):
                value = self._rows[digest].get(key)
                if key in ('duration_ms', 'favorite'):
                    return value if value is not None else -1
                return (Path(value).name if key == 'path' else str(value or '')).casefold()
            self._matches.sort(key=sort_value, reverse=header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder)
        valid = set(self._matches)
        self._selected = [d for d in self._selected if d in valid]
        if focus in valid:
            self._selected = [focus]
            page = self._matches.index(focus) // self.PAGE_SIZE
        self.show_page(page)

    def show_page(self, page):
        pages = max(1, (len(self._matches) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self._page = max(0, min(page, pages - 1))
        start = self._page * self.PAGE_SIZE
        rows = [self._rows[d] for d in self._matches[start:start + self.PAGE_SIZE]]
        self.prev.setEnabled(self._page > 0)
        self.next.setEnabled(self._page + 1 < pages)
        self.counter.setText(f'{self._page + 1} / {pages}   ({len(self._matches)})')
        t = self.table
        t.blockSignals(True)
        t.clearContents()
        t.setRowCount(len(rows))
        t.verticalHeader().setVisible(False)
        for i, row in enumerate(rows):
            ms = row.get('duration_ms')
            duration = f'{ms//60000:02d}:{ms//1000%60:02d}' if ms is not None else '—'
            for j, value in enumerate(('★' if row.get('favorite') else '', Path(row['path']).name,
                    row.get('map'), row.get('date'), row.get('version'), duration, row.get('group'),
                    row.get('tags'), row.get('note'))):
                item = QTableWidgetItem('—' if value is None else str(value))
                item.setData(Qt.ItemDataRole.UserRole, row['digest'])
                item.setToolTip(row['path'])
                t.setItem(i, j, item)
                if row['digest'] in self._selected:
                    item.setSelected(True)
        t.blockSignals(False)
        self.update_selection()

    def selection(self):
        start = self._page * self.PAGE_SIZE
        visible = self._matches[start:start + self.PAGE_SIZE]
        chosen = [visible[i.row()] for i in sorted(self.table.selectionModel().selectedRows(), key=lambda i: i.row())]
        self._selected = chosen + [d for d in self._selected if d not in visible]
        self.update_selection()

    def update_selection(self):
        rows = self.selected()
        digest = rows[0]['digest'] if rows else None
        target = self.navigation.target
        if target and (not rows or digest != target.digest or Path(rows[0]['path']).absolute() != target.path):
            self.navigation.cancel()
            self.seek_timer.stop()
        changed = digest != self._current_digest or not digest
        if changed:
            self._current_digest = digest
            self.data = (self.store.load(digest) or {}) if digest else {}
            self.preview()
        summary = text('已选', 'Selected') + f' {len(rows)} / {len(self._rows)}'
        if rows:
            summary += '   |   ' + Path(rows[0]['path']).name
            if not self.data:
                summary += text('   需重新分析', '   Rebuild required')
        self.title.setText(summary)
        self.report_button.setEnabled(bool(self.data))
        self.replay_button.setEnabled(bool(rows))
        self.edit_button.setEnabled(len(rows) == 1)
        self.remove_button.setEnabled(bool(rows))
        self.clear_button.setEnabled(bool(rows))
        if changed or isinstance(self.tabs.currentWidget(), (AuditPage, CareerPage)):
            self.refresh_page()

    def preview(self):
        self.thumbnail.clear()
        self.thumbnail.setToolTip('')
        self.details.clear()
        if not self.data:
            self.details.setText(text('选择一场回放可预览首个采样位置并查看战报。', 'Select a replay to preview positions and open its report.')
                                 if not self._selected else text('缺少战报，请重新分析。', 'Report missing. Rebuild this replay.'))
            return
        units = self.data.get('units', [])
        players = self.data.get('players', [])
        names = ', '.join(str(p['name']) for p in players[:8] if p.get('name'))
        self.details.setText(f"{self.data.get('map') or '—'}   |   {len(players)} {text('玩家', 'players')}   |   "
                             f"{len(units)} {text('单位记录', 'unit records')}\n{names[:160]}")
        points = [(x, z, u.get('side')) for u in units for _, x, z in u.get('points', [])[:1]]
        self.thumbnail.setToolTip(text('单位首次采样位置', 'First sampled unit positions'))
        if not points:
            self.thumbnail.setText(text('无位置数据', 'No positions'))
            return
        xs, zs, _ = zip(*points)
        left, bottom = min(xs), min(zs)
        width, height = max(xs) - left, max(zs) - bottom
        scale = min(168 / max(1, width), 88 / max(1, height))
        image = QPixmap(180, 100)
        image.fill(QColor(orbit_colors()['night']))
        painter = QPainter(image)
        colors = {'Alpha': '#73baff', 'Bravo': '#ff8675'}
        for x, z, side in points:
            color = QColor(colors.get(side, '#dce1de'))
            painter.fillRect(round(89 + (x - left - width / 2) * scale),
                             round(49 - (z - bottom - height / 2) * scale), 3, 3, color)
        painter.end()
        self.thumbnail.setPixmap(image)

    def refresh_page(self, *_):
        page = self.tabs.currentWidget()
        if page in self.pages:
            page.refresh()

    def edit(self):
        rows = self.selected()
        if len(rows) != 1:
            self.status.setText(text('请选择一场回放', 'Select one replay'))
            return
        row = rows[0]
        dialog = QDialog(self)
        dialog.setWindowTitle(text('回放资料', 'Replay metadata'))
        form = QFormLayout(dialog)
        favorite = QCheckBox(text('收藏', 'Favorite'))
        favorite.setChecked(bool(row.get('favorite')))
        form.addRow(favorite)
        group, tags = QLineEdit(row.get('group') or ''), QLineEdit(row.get('tags') or '')
        note = QTextEdit()
        note.setPlainText(row.get('note') or '')
        form.addRow(text('分组','Group'), group)
        form.addRow(text('标签','Tags'), tags)
        form.addRow(text('备注','Note'), note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            self.store.update(row['digest'], favorite=favorite.isChecked(), group=group.text(),
                              tags=tags.text(), note=note.toPlainText())
            self.reload()

    def remove(self):
        rows = self.selected()
        if not rows or self._job:
            return
        if QMessageBox.question(self, self.windowTitle(), text('仅移除选中记录，保留源文件？',
                'Remove selected records and keep source files?')) == QMessageBox.StandardButton.Yes:
            for row in rows:
                self.store.remove(row['digest'])
            self.reload()

    def pick(self):
        paths, _ = QFileDialog.getOpenFileNames(self, self.windowTitle(), '', 'Replay (*.zip *.replay)')
        self.start(paths)

    def folder(self):
        path = QFileDialog.getExistingDirectory(self, self.windowTitle())
        if path:
            self.start([path])

    def watch(self):
        path = QFileDialog.getExistingDirectory(self, self.windowTitle())
        if path:
            self.store.put('watch_path', path)
            self.watching.setToolTip(path)
            self.watching.setChecked(True)
            self.scan()

    def scan(self):
        if self.isVisible() and self.watching.isChecked() and not self._job and not self.navigation.target:
            path = self.store.get('watch_path', '')
            if path:
                self.start([path], auto=True)

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        self.start(paths)
        event.acceptProposedAction()

    def rebuild(self):
        self.start([r['path'] for r in self.selected()], force=True)

    @property
    def _job(self):
        return self._imports.current

    @_job.setter
    def _job(self, job):
        self._imports.replace(job)

    def cancel(self):
        self._imports.cancel(drain=True)
        self._requested = None
        self.navigation.cancel()
        self.seek_timer.stop()

    def errors(self):
        QMessageBox.information(self, self.windowTitle(), '\n'.join(self._errors[-30:]) or text('无错误','No errors'))

    def start(self, paths, *, force=False, expected=None, auto=False):
        if not paths or self._disposed:
            return
        if self._job:
            self.status.setText(text('请等待当前任务结束', 'Wait for the active job'))
            return
        self._auto = auto
        self._errors.clear()
        self._last = None
        job = Import(paths, force, expected)
        if auto:
            job.known = {p: sig for p, (digest, sig) in self._verified.items() if digest in self._rows}
            job.existing = {d: Path(r['path']) for d, r in self._rows.items()}
        try:
            self._imports.submit(job, QThreadPool.globalInstance(), [
                (job.events.progress, self.import_progress),
                (job.events.completed, self.indexed),
                (job.events.done, self.finished_import),
            ], priority=-1)
        except RuntimeError as exc:
            self.cancel()
            self._errors.append(str(exc))
            self.status.setText(str(exc))

    def _current_import(self):
        return self._imports.accepts(self.sender())

    def import_progress(self, message):
        if self._current_import():
            self.status.setText(message)

    def indexed(self, path, digest, signature, error):
        if not self._current_import():
            return
        if error:
            self._errors.append(f'{path}: {error}')
            return
        self._last = digest
        if not self._job.expected:
            self._verified[Path(path)] = digest, signature

    def finished_import(self):
        job = self._imports.finish(self.sender())
        if job is None:
            return
        self.status.setText(text('错误数：','Errors: ') + str(len(self._errors)) if self._errors else
                            text('已取消','Cancelled') if job.cancel.is_set() else text('完成','Ready'))
        if job.expected:
            if not job.cancel.is_set() and self._last == job.expected:
                self.open_target()
            else:
                self.navigation.cancel()
            return
        requested, self._requested = self._requested, None
        if not self._auto or self._last:
            self.reload(None if self._auto or job.force or requested or job.cancel.is_set() else self._last,
                        rebuilt=job.force)
        if requested and self._last and not job.cancel.is_set():
            binding, state = requested
            if (binding.current(self.replay) and self._last == state.digest
                    and self.replay.replay_state().matches(state.path, state.digest)):
                if self._last not in self._matches:
                    self.reset_filters()
                self.filter(focus=self._last)
                self.tabs.setCurrentIndex(1)
            else:
                self.status.setText(text('回放文件已替换，请重新打开', 'Replay replaced; reopen it'))

    @property
    def replay(self):
        current = getattr(self.host, 'current_replay', None)
        return current() if current is not None else self._player

    @replay.setter
    def replay(self, player):
        if player is not self._player:
            self.navigation.cancel()
            self.seek_timer.stop()
            self._player = player

    def analyze_replay(self, player):
        self.replay = player
        state = player.replay_state()
        if self._disposed or not state.path or not state.digest or state.pending:
            return
        # Returning from a jump must not reimport or rebuild the active report.
        rows = self.selected()
        if rows and self.data and self.bound(rows[0]):
            self.navigation.cancel()
            self.seek_timer.stop()
            return
        if self._job:
            self.status.setText(text('请等待当前任务结束', 'Wait for the active job'))
            return
        self.navigation.cancel()
        self.seek_timer.stop()
        self._requested = ReplayBinding.capture(player), state
        self.start([str(state.path)])

    def position(self):
        rows = self.selected()
        return self.replay.replay_state().position_ms if rows and self.bound(rows[0]) else 0

    def bound(self, row):
        player = self.replay
        return player is not None and player.replay_state().matches(row['path'], row['digest'])

    def seek_match(self, digest, ms, unit=None, *, position=None):
        if digest not in self._matches or self._job:
            self.status.setText(text('请等待任务完成并检查筛选条件。', 'Wait for the active job and check filters.'))
            return
        self.filter(focus=digest)
        if self._current_digest != digest or self._selected != [digest]:
            self.status.setText(text('目标回放已不在筛选结果中。', 'The replay is no longer in the filtered library.'))
            return
        self.seek(ms, unit, position=position)

    def seek_loss(self, ms, unit):
        target = max(0, ms - 10_000)
        # NetIds can be recycled. Only select the same sampled life at the earlier time.
        matches = [u for u in self.data.get('units', ())
                   if u['id'] == unit and u.get('lost_ms') == ms]
        life = matches[0] if len(matches) == 1 else None
        position = None
        if life:
            nearest = min((p for p in life['points'] if None not in p),
                          key=lambda p: abs(p[0] - target), default=None)
            if nearest:
                position = tuple(nearest[1:])
        present = life and life['first_ms'] <= target <= life['last_ms']
        self.seek(target, unit if present else None, position=position, loss=(unit, ms))

    def seek(self, ms, unit=None, *, position=None, loss=None):
        rows = self.selected()
        if not rows or self._job:
            self.status.setText(text('请先选择回放并等待任务结束', 'Select a replay and wait for the active job'))
            return
        row = rows[0]
        self.seek_timer.stop()
        match = self.pages[0]
        player = (match.player.currentData() if self.tabs.currentWidget() is match
                  and match.tabs.currentIndex() in (2, 4, 5) else None)
        self.navigation.request(row, ms, unit, position=position, player_id=int(player) if player else None,
                                loss=loss)
        self.start([row['path']], expected=row['digest'])

    def _activate_player(self):
        activate = getattr(self.host, 'activate_replay', None)
        if activate is not None:
            return activate()
        if self.replay is not None:
            self.replay.show()
            self.replay.raise_()
        return self.replay

    def _unavailable(self, reason):
        self.status.setText(text('回放尚未就绪', 'Replay is not ready') if reason == 'busy'
                            else text('无法定位此时刻', 'Time unavailable'))

    def open_target(self):
        if self.navigation.verified(self._last):
            self.seek_timer.start()

    def finish_seek(self):
        if not self.navigation.poll():
            self.seek_timer.stop()


class AnalyticsPage(_AnalyticsView, BasePage):
    def on_data_changed(self, snapshot):
        for page in self.pages:
            if isinstance(page, CareerPage):
                page.source_changed()

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        self.scan_timer.stop()
        self.cancel()
        self._imports.dispose()
        for page in self.pages:
            if isinstance(page, (AuditPage, CareerPage)):
                page.dispose()


class Center(_AnalyticsView, QDialog):
    """Standalone analytics dialog for callers without a page manager."""


def show_center(host, replay=None):
    if hasattr(host, 'page_manager'):
        from badata_ui.shell.page_manager import PageId
        center = host.page_manager.activate(PageId.ANALYTICS)
        if center is None:
            return
    else:
        center = getattr(host, 'analytics_window', None)
        if center is None:
            try:
                center = Center(host, replay)
            except (OSError, sqlite3.Error, ValueError) as exc:
                QMessageBox.warning(host, text('数据分析','Analytics'), str(exc))
                return
            host.analytics_window = center
        center.showNormal()
        center.raise_()
        center.activateWindow()
    if replay is not None:
        center.analyze_replay(replay)
    return center
