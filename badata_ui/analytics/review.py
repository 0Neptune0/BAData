"""Replay event browser and personal review intervals."""
from collections import Counter
from html import escape

from PySide6.QtCore import QIODevice, QSaveFile, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
                               QSpinBox, QSplitter, QVBoxLayout, QWidget)

from badata.i18n.i18n import get_language


def _t(zh, en):
    return en if get_language() == 'en' else zh


def _text(value):
    return '?' if value is None else str(value)


def _clock(ms):
    if ms is None:
        return '?'
    minutes, rest = divmod(ms, 60000)
    return f'{minutes:02}:{rest // 1000:02}.{rest % 1000:03}'

_PEAKS = ('peak_blue', 'peak_red', 'peak_events')


def _distribution(events):
    return Counter(_text(e.get('kind')) for e in events if e.get('kind') not in _PEAKS)


def _event_line(event):
    unit = event.get('unit')
    suffix = '' if unit is None else f'  #{unit}'
    return f"{_clock(event.get('ms'))}  {_text(event.get('kind'))}  {_text(event.get('label'))}{suffix}"


def _mark_line(mark):
    snapshot = mark.get('snapshot')
    line = f"{_clock(mark['start'])} → {_clock(mark['end'])}"
    if snapshot:
        line += '  #' + _text(snapshot['unit'])
        if snapshot['camera'] is not None:
            line += '  3D'
    return line + '  ' + mark['note']


def _swatch(color):
    image = QPixmap(12, 12)
    image.fill(QColor(color))
    return QIcon(image)


def _button(row, title, action):
    button = QPushButton(title)
    button.setAutoDefault(False)
    button.clicked.connect(action)
    row.addWidget(button)

    return button

class ReviewPage(QWidget):
    def __init__(self, center):
        super().__init__(center)
        self.center = center
        self.digest = None
        self.events = []
        self.filtered = []
        self.marks = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        tools = QHBoxLayout()
        layout.addLayout(tools)
        self.kind = QComboBox()
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(_t('事件、时间或 #单位', 'Event, time or #unit'))
        tools.addWidget(self.kind)
        tools.addWidget(self.search, 1)
        _button(tools, _t('上一条', 'Previous'), lambda: self._step(-1))
        _button(tools, _t('下一条', 'Next'), lambda: self._step(1))
        _button(tools, _t('跳转', 'Go'), self._jump_event)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        split = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(split, 1)
        self.event_list = QListWidget()
        self.event_list.setUniformItemSizes(True)
        self.event_list.itemActivated.connect(self._jump_event)
        split.addWidget(self.event_list)
        personal = QWidget()
        lower = QVBoxLayout(personal)
        lower.setContentsMargins(0, 0, 0, 0)
        actions = QHBoxLayout()
        lower.addLayout(actions)
        _button(actions, _t('新区间', 'New interval'), self._new)
        _button(actions, _t('捕捉当前', 'Capture now'), self._capture)
        _button(actions, _t('编辑', 'Edit'), self._edit)
        _button(actions, _t('恢复起点', 'Restore start'), self._restore)
        _button(actions, _t('到终点', 'Go to end'), self._end)
        _button(actions, _t('删除', 'Delete'), self._delete)
        actions.addStretch()
        self.export_button = _button(actions, _t('导出报告', 'Export report'), self._export)
        self.export_button.setEnabled(False)
        self.bookmarks = QListWidget()
        self.bookmarks.itemActivated.connect(self._restore)
        lower.addWidget(self.bookmarks)
        split.addWidget(personal)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 1)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.kind.currentIndexChanged.connect(self._filter)
        self.search.textChanged.connect(self._filter)

    def refresh(self):
        rows = self.center.selected()
        data = self.center.data or {}
        self.digest = rows[0]['digest'] if rows and data else None
        self.setEnabled(bool(self.digest))
        self.status.clear()
        self.events = sorted(data.get('events') or [], key=lambda e: (
            e.get('ms') is None, e.get('ms')))
        counts = _distribution(self.events)
        self.event_total = sum(counts.values())
        markers = {e.get('kind') for e in self.events if e.get('kind') in _PEAKS}
        with QSignalBlocker(self.kind):
            self.kind.clear()
            self.kind.addItem(_t('事件与标记', 'Events and markers'))
            for kind, count in counts.most_common():
                self.kind.addItem(f'{kind} ({count})', kind)
            for kind in sorted(markers):
                self.kind.addItem(_t('标记 · ', 'Marker · ') + kind, kind)
        self._filter()
        self.marks = []
        self.export_button.setEnabled(False)
        if self.digest:
            try:
                self.marks = self._read_marks()
                self.export_button.setEnabled(True)
            except Exception as exc:
                self.status.setText(_t('书签读取失败：', 'Cannot read bookmarks: ') + str(exc))
        else:
            self.status.setText(_t('请选择回放', 'Select a replay'))
        self._show_marks()

    def _filter(self):
        kind = self.kind.currentData()
        query = self.search.text().strip().casefold()
        self.filtered = [e for e in self.events if (kind is None or _text(e.get('kind')) == kind)
                         and (not query or query in _event_line(e).casefold())]
        self.event_list.clear()
        self.event_list.addItems([_event_line(e) for e in self.filtered])
        self.summary.setText(self._summary())

    def _summary(self):
        counts = _distribution(self.filtered)
        total = sum(counts.values())
        parts = [f"{_t('事件', 'Events')} {total}/{self.event_total}"]
        if len(self.filtered) > total:
            parts.append(f"{_t('峰值标记', 'Peak markers')} {len(self.filtered) - total}")
        return ' · '.join(parts + [f'{k}: {n}' for k, n in counts.most_common()])

    def _current(self):
        rows = self.center.selected()
        return bool(self.digest and rows and rows[0]['digest'] == self.digest)

    def _matching(self):
        replay = self.center.replay
        if self._current() and replay is not None:
            state = replay.replay_state()
            review = replay.review_session
            if (not state.loading and not state.pending and review.replay_id == self.digest
                    and review.actual_ms is not None):
                return replay
        self.status.setText(_t('请先加载所选回放', 'Load the selected replay first'))
        return None

    def _step(self, direction):
        if not self._current():
            return
        row = self.event_list.currentRow()
        if row == -1:
            replay = self.center.replay
            position = (self.center.position() if replay is not None and not replay.replay_state().loading
                        and replay.review_session.replay_id == self.digest else None)
            indices = range(len(self.filtered)) if direction > 0 else reversed(range(len(self.filtered)))
        else:
            position = None
            indices = range(row + direction, len(self.filtered) if direction > 0 else -1, direction)
        for i in indices:
            ms = self.filtered[i].get('ms')
            if ms is not None and (position is None or direction * (ms - position) > 0):
                self.event_list.setCurrentRow(i)
                self._jump_event()
                return
        self.status.setText(_t('该方向没有更多已知时间的事件', 'No more timed events in this direction'))

    def _jump_event(self):
        row = self.event_list.currentRow()
        if row < 0 or self.filtered[row].get('ms') is None:
            self.status.setText(_t('请选择有时间的事件', 'Select a timed event'))
        elif self._current():
            event = self.filtered[row]
            self.status.clear()
            if event.get('kind') == 'death':
                self.center.seek_loss(event['ms'], event.get('unit'))
            else:
                self.center.seek(event['ms'], event.get('unit'))

    def _read_marks(self):
        marks = self.center.store.get('review:' + self.digest, [])
        if not isinstance(marks, list):
            raise ValueError(_t('书签格式错误', 'Invalid bookmarks'))
        for mark in marks:
            snapshot = mark.get('snapshot')
            if (not 0 <= mark['start'] <= mark['end'] or not isinstance(mark['note'], str)
                    or not QColor(mark['color']).isValid() or (snapshot is not None and
                    (not isinstance(snapshot, dict) or 'camera' not in snapshot or
                     (snapshot['unit'] is not None and type(snapshot['unit']) is not int)))):
                raise ValueError(_t('书签格式错误', 'Invalid bookmarks'))
        return marks

    def _show_marks(self):
        self.bookmarks.clear()
        for mark in self.marks:
            item = QListWidgetItem(_swatch(mark['color']), _mark_line(mark), self.bookmarks)
            item.setToolTip(mark['note'])

    def _save(self, digest, previous, marks):
        if digest != self.digest or not self._current():
            return
        try:
            if self._read_marks() != previous:
                self.status.setText(_t('书签已变动，请刷新', 'Bookmarks changed. Refresh first.'))
                return
            marks.sort(key=lambda m: m['start'])
            self.center.store.put('review:' + digest, marks)
        except Exception as exc:
            self.status.setText(_t('未保存：', 'Not saved: ') + str(exc))
            return
        self.marks = marks
        self._show_marks()
        self.status.setText(_t('已保存', 'Saved'))

    def _new(self):
        row = self.event_list.currentRow()
        ms = self.filtered[row].get('ms') if row >= 0 else None
        if ms is None:
            if not self._matching():
                return
            ms = self.center.position()
        self._editor(dict(start=ms, end=ms, note='', snapshot=None))

    def _capture(self):
        replay = self._matching()
        if replay is None:
            return
        ms = self.center.position()
        snapshot = replay.capture_bookmark()
        self._editor(dict(start=ms, end=ms, note='', snapshot=snapshot))

    def _edit(self):
        row = self.bookmarks.currentRow()
        if row >= 0:
            self._editor(self.marks[row], row)

    def _editor(self, mark, row=None):
        digest, previous = self.digest, self.marks
        dialog = QDialog(self)
        dialog.setWindowTitle(_t('个人区间书签', 'Personal interval bookmark'))
        form = QFormLayout(dialog)
        start, end = QSpinBox(), QSpinBox()
        duration = self.center.data.get('duration_ms')
        for field, key in ((start, 'start'), (end, 'end')):
            field.setRange(0, duration if duration is not None else 2147483647)
            field.setValue(mark[key])
            field.setSuffix(' ms')
        start.valueChanged.connect(end.setMinimum)
        end.setMinimum(start.value())
        form.addRow(_t('起点', 'Start'), start)
        form.addRow(_t('终点', 'End'), end)
        snapshot = mark['snapshot']
        if snapshot:
            start.setReadOnly(True)
            view = '3D' if snapshot['camera'] is not None else _t('无镜头', 'No camera')
            form.addRow(_t('捕捉', 'Snapshot'), QLabel(f"{view} · #{_text(snapshot['unit'])}"))
        colors = QComboBox()
        for value, name in (('#438ddd', _t('蓝', 'Blue')), ('#d45757', _t('红', 'Red')),
                            ('#24a574', _t('绿', 'Green')), ('#e2a332', _t('金', 'Gold'))):
            colors.addItem(_swatch(value), name, value)
        colors.setCurrentIndex(max(0, colors.findData(mark.get('color', ''))))
        form.addRow(_t('颜色', 'Color'), colors)
        note = QPlainTextEdit()
        note.setPlainText(mark['note'])
        form.addRow(_t('批注', 'Note'), note)
        buttons = QDialogButtonBox()
        buttons.addButton(_t('保存', 'Save'), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(_t('取消', 'Cancel'), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            updated = dict(mark, start=start.value(), end=end.value(), color=colors.currentData(),
                           note=note.toPlainText())
            marks = previous.copy()
            if row is None:
                marks.append(updated)
            else:
                marks[row] = updated
            self._save(digest, previous, marks)
            if self.marks is marks:
                self.bookmarks.setCurrentRow(marks.index(updated))
        dialog.deleteLater()

    def _delete(self):
        row = self.bookmarks.currentRow()
        digest, previous = self.digest, self.marks
        if row >= 0 and QMessageBox.question(self, _t('删除', 'Delete'), _t(
                '删除所选区间及批注？', 'Delete this interval and note?')) == QMessageBox.StandardButton.Yes:
            self._save(digest, previous, previous[:row] + previous[row + 1:])

    def _end(self):
        row = self.bookmarks.currentRow()
        if row >= 0 and self._matching():
            self.status.clear()
            self.center.seek(self.marks[row]['end'])

    def _restore(self):
        row = self.bookmarks.currentRow()
        replay = self._matching()
        if row < 0 or replay is None:
            return
        mark = self.marks[row]
        snapshot = mark['snapshot']
        self.status.clear()
        if snapshot is None:
            self.center.seek(mark['start'])
            return
        binding = replay.review_session.binding

        def done(actual):
            if (self.center.replay is not replay or binding != replay.review_session.binding
                    or self._matching() is not replay):
                return
            if actual is None:
                self.status.setText(_t('跳转失败', 'Seek failed'))
                return
            messages = [_clock(actual)]
            unit_ok, camera_ok = replay.restore_bookmark(snapshot)
            if not unit_ok:
                messages.append(_t('单位不可用', 'Unit unavailable'))
            if not camera_ok:
                messages.append(_t('镜头未恢复，请检查 3D 视图', 'Camera not restored; check 3D view'))
            self.status.setText(' · '.join(messages))

        replay.seek_bookmark(mark['start'], done)

    def _export(self):
        if not self._current():
            return
        data = self.center.data
        digest = self.digest
        if not self.export_button.isEnabled():
            return
        title = _t('复盘报告', 'Replay review')
        path, selected = QFileDialog.getSaveFileName(self, title, 'review',
            _t('图表报告', 'Chart report') + ' (*.html);;' + _t('文本', 'Text') + ' (*.txt)')
        if not path or self.digest != digest or not self._current():
            return
        try:
            marks = self._read_marks()
        except Exception as exc:
            self.status.setText(_t('书签读取失败：', 'Cannot read bookmarks: ') + str(exc))
            self.export_button.setEnabled(False)
            return
        lines = [title, self.digest, f"{_text(data.get('map'))} · {_text(data.get('date'))} · "
                 f"{_text(data.get('version'))} · {_clock(data.get('duration_ms'))}", '',
                 _t('个人区间与批注', 'Personal intervals and notes')]
        lines.extend(f"{m['color']}  {_mark_line(m)}" for m in marks)
        lines.extend(['', self._summary()])
        lines.extend(map(_event_line, self.filtered))
        lines.extend(['', _t('数据警告', 'Data warnings')])
        lines.extend(map(str, data.get('warnings') or []))
        if not path.lower().endswith(('.html', '.txt')):
            path += '.txt' if '*.txt' in selected else '.html'
        text = '\n'.join(lines) + '\n'
        if path.lower().endswith('.html'):
            counts = _distribution(self.filtered)
            peak = max(counts.values(), default=1)
            chart = ''.join(f'<tr><td>{escape(label)}</td><td><meter min="0" max="{peak}" value="{n}"></meter></td><td>{n}</td></tr>'
                            for label, n in counts.most_common())
            chart = (f'<table>{chart}</table>' if counts else
                     '<p>' + _t('当前筛选下无可统计事件', 'No events to count for this filter') + '</p>')
            heading = _t('筛选事件分布', 'Filtered events by type')
            text = (f'<!doctype html><meta charset="utf-8"><title>{title}</title>'
                    '<style>body{font:16px sans-serif;margin:2rem}meter{width:45vw}td{padding:.3em}pre{white-space:pre-wrap}</style>'
                    f'<h1>{title}</h1><h2>{heading}</h2>{chart}<pre>{escape(text)}</pre>')
        body = text.encode('utf-8')
        target = QSaveFile(path)
        if (not target.open(QIODevice.OpenModeFlag.WriteOnly) or target.write(body) != len(body)
                or not target.commit()):
            self.status.setText(_t('导出失败：', 'Export failed: ') + target.errorString())
            return
        self.status.setText(_t('已导出：', 'Exported: ') + path)
