"""Local replay bookmarks, camera snapshots, view presets and shareable citations."""
from collections import deque
import hashlib
import json
from pathlib import Path
import re

from PySide6.QtCore import QIODevice, QLockFile, QSaveFile, QStandardPaths, Qt, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QPushButton, QVBoxLayout)

from badata.i18n.display_formats import replay_time
from badata.i18n.i18n import tr


def replay_identity(path):
    """Hash replay contents, not its filename. Call from the loader worker."""
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_ms(value):
    return type(value) is int and value >= 0


def _clock(ms):
    return replay_time(ms)


def _payload(value):
    if not isinstance(value, dict):
        raise ValueError('Expected an object')
    return json.loads(json.dumps(value, allow_nan=False))


class _ReviewStore:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        try:
            with self.path.open(encoding='utf-8') as stream:
                data = json.load(stream)
        except FileNotFoundError:
            return {'version': 1, 'replays': {}, 'presets': {}}
        if (not isinstance(data, dict) or data.get('version') != 1
                or not all(isinstance(data.get(k), dict) for k in ('replays', 'presets'))):
            raise ValueError('Unsupported replay review data')
        for replay in data['replays'].values():
            if (not isinstance(replay, dict) or not isinstance(replay.get('bookmarks'), list)
                    or not isinstance(replay.get('cameras'), dict)):
                raise ValueError('Invalid review entry')
        return data

    def change(self, update):
        # Lock the whole read/modify/commit across app processes without waiting in the GUI.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(self.path) + '.lock')
        if not lock.tryLock(0):
            raise OSError(f'Replay review storage unavailable: {lock.error()}')
        try:
            data = self.load()
            update(data)
            body = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')
            self._write(body)
        finally:
            lock.unlock()

    def _write(self, body):
        # QSaveFile preserves the old file on write or commit failure.
        target = QSaveFile(str(self.path))
        target.setDirectWriteFallback(False)
        if not target.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(target.errorString())
        if target.write(body) != len(body):
            target.cancelWriting()
            raise OSError(target.errorString())
        if not target.commit():
            raise OSError(target.errorString())


class ReplayReview(QGroupBox):
    """UI helper. Setters return success; seek returns the applied ms or None."""
    bookmark_markers_changed = Signal(object)  # list[(marker_id, target_ms, name)]
    bookmark_available_changed = Signal(bool)

    def __init__(self, *, seek, seek_async=None, get_camera=None, set_camera=None, get_preset=None, set_preset=None,
                 parent=None, store_path=None, builtin_presets=None, embedded=False):
        super().__init__('' if embedded else tr('回放复盘'), parent)
        if embedded:
            self.setFlat(True)
        if store_path is None:
            directory = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
            store_path = Path(directory) / 'replay-review.json' if directory else None
        self._store = _ReviewStore(store_path) if store_path is not None else None
        self._seek = seek
        self._seek_async = seek_async
        self._getters = get_camera, get_preset
        self._setters = set_camera, set_preset
        self._replay = self._actual = None
        self._label = ''
        self._binding = 0
        self._seeking = False
        self._history = deque(maxlen=100)
        self._citation = ()
        self._markers = {}
        self._bookmark_available = False
        self._builtin_presets = _payload(builtin_presets if builtin_presets is not None else {
            '常规': {'camera_overlay': True, 'nominal_water': True, 'vegetation': True, 'shot_preview': False},
            '简洁': {'camera_overlay': False, 'nominal_water': False, 'vegetation': False, 'shot_preview': False},
        })
        layout = QVBoxLayout(self)
        if embedded:
            layout.setContentsMargins(0, 0, 0, 0)
        self.bookmarks = QListWidget(self)
        self.bookmarks.setAlternatingRowColors(True)
        if not embedded:
            self.bookmarks.setMaximumHeight(110)
        self.bookmarks.itemActivated.connect(lambda _: self._jump())
        layout.addWidget(self.bookmarks, 1)
        bookmark_tools = QGridLayout() if embedded else QHBoxLayout()
        layout.addLayout(bookmark_tools)
        self._add_button = self._button(bookmark_tools, '添加书签', self.add_bookmark)
        self._add_button.setProperty('orbit', 'primary')
        self._jump_button = self._button(bookmark_tools, '跳到书签', self._jump)
        self._drop_button = self._button(bookmark_tools, '移除书签', self._drop_bookmark)
        self._drop_button.setProperty('orbit', 'plain')
        self._back_button = self._button(bookmark_tools, '返回跳转前', self._back)
        self._copy_button = self._button(bookmark_tools, '复制当前引用', self._copy)
        camera_tools = QGridLayout() if embedded else QHBoxLayout()
        layout.addLayout(camera_tools)
        self._camera_save = self._button(camera_tools, '保存镜头', lambda: self._save_state(0))
        self._camera_apply = self._button(camera_tools, '应用镜头', lambda: self._apply_state(0))
        self._camera_time = self._button(camera_tools, '恢复镜头与时间', lambda: self._apply_state(0, with_time=True))
        preset_tools = QGridLayout() if embedded else QHBoxLayout()
        layout.addLayout(preset_tools)
        self._preset_save = self._button(preset_tools, '保存视图预设', lambda: self._save_state(1))
        self._preset_apply = self._button(preset_tools, '应用视图预设', lambda: self._apply_state(1))
        self._builtin_apply = self._button(preset_tools, '内置显示预设', self._apply_builtin)
        self.status = QLabel(self)
        self.status.setProperty('orbit', 'meta')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.bookmarks.currentRowChanged.connect(self._sync_actions)
        self._reload()

    def _button(self, layout, label, callback):
        button = QPushButton(tr(label), self)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        if isinstance(layout, QGridLayout):
            row, col = divmod(layout.count(), 2)
            layout.addWidget(button, row, col)
        else:
            layout.addWidget(button)
        return button

    @property
    def replay_id(self):
        return self._replay

    @property
    def actual_ms(self):
        return self._actual

    @property
    def binding(self):
        """Changes even if the same recording is opened a second time."""
        return self._binding

    def bind_replay(self, replay_id, label=''):
        """Supply a SHA-256 content ID, or None to clear the old replay context."""
        self._replay = replay_id if isinstance(replay_id, str) and re.fullmatch('[0-9a-f]{64}', replay_id) else None
        self._label = ' '.join(str(label).splitlines())
        self._actual = None
        self._binding += 1
        self._history.clear()
        self._citation = ()
        self._report('')
        self._reload()

    def set_position(self, actual_ms):
        actual = actual_ms if self._replay is not None and _valid_ms(actual_ms) else None
        if actual != self._actual:
            self._citation = ()
        self._actual = actual
        self._sync_actions()

    def remember_position(self, end_ms):
        """Persist an applied cursor on exit, keeping the previous one on a fresh open."""
        if not self.can_add_bookmark or not self._actual or self._actual == self._saved_position:
            return
        replay = self._replay
        position = self._actual if self._actual < end_ms else None

        def update(data):
            entry = self._entry(data, replay)
            if position is None:
                entry.pop('resume_ms', None)
            else:
                entry['resume_ms'] = position

        if (position is not None or self._saved_position is not None) and self._change(update):
            self._saved_position = position

    @property
    def saved_position(self):
        return self._saved_position

    def set_citation_context(self, *, unit=None, event=None):
        """Set context for the current position; call after set_position()."""
        self._citation = tuple((label, ' '.join(str(value).split()))
                               for label, value in (('单位', unit), ('事件', event))
                               if value is not None and str(value).strip()) if self._actual is not None else ()

    def log_seek(self, target_ms, actual_ms, *, previous_ms=None):
        """Record an external explicit seek, not a playback tick. None means refused."""
        if not self._seeking and self._replay is not None and _valid_ms(target_ms):
            self._record_seek(target_ms, actual_ms, previous_ms)

    def _record_seek(self, target, actual, previous):
        if _valid_ms(actual):
            if _valid_ms(previous) and previous != actual:
                self._history.append((previous, target, actual))
            self.set_position(actual)
            self._report(tr('跳转目标：{target} · 实际落点：{actual}').format(
                target=_clock(target), actual=_clock(actual)))
        else:
            self._report(tr('跳转目标：{target} · 未跳转').format(target=_clock(target)))

    @property
    def can_add_bookmark(self):
        return self._store is not None and self._replay is not None and self._actual is not None

    def _sync_actions(self, *_):
        available = self._store is not None
        current = self._replay is not None
        selected = current and self.bookmarks.currentItem() is not None
        can_add = self.can_add_bookmark
        self._add_button.setEnabled(can_add)
        if self._bookmark_available != can_add:
            self._bookmark_available = can_add
            self.bookmark_available_changed.emit(can_add)
        self._drop_button.setEnabled(available and selected)
        self._jump_button.setEnabled(selected)
        self._back_button.setEnabled(current and bool(self._history))
        if self._history:
            previous, target, actual = self._history[-1]
            self._back_button.setToolTip(tr('返回请求：{previous} · 上次目标：{target} · 上次落点：{actual}').format(
                previous=_clock(previous), target=_clock(target), actual=_clock(actual)))
        else:
            self._back_button.setToolTip('')
        self._copy_button.setEnabled(current and self._actual is not None)
        self._camera_save.setEnabled(available and current and self._getters[0] is not None)
        self._camera_apply.setEnabled(available and current and self._setters[0] is not None)
        self._preset_save.setEnabled(available and self._getters[1] is not None)
        self._camera_time.setEnabled(available and current and self._setters[0] is not None)
        self._preset_apply.setEnabled(available and self._setters[1] is not None)
        self._builtin_apply.setEnabled(bool(self._builtin_presets) and self._setters[1] is not None)

    def _show_error(self, error):
        self.status.setText(tr('无法读取、保存或应用本地复盘数据。'))
        self.status.setToolTip(str(error))

    def _report(self, text):
        self.status.setToolTip('')
        self.status.setText(text)

    def _reload(self):
        self.bookmarks.clear()
        self._markers.clear()
        self._saved_position = None
        markers = []
        if self._replay is not None and self._store is not None:
            try:
                duplicates = {}
                entry = self._entry(self._store.load(), self._replay)
                saved = entry.get('resume_ms')
                if _valid_ms(saved):
                    self._saved_position = saved
                for row in entry['bookmarks']:
                    if (not isinstance(row, dict) or not _valid_ms(row.get('target_ms'))
                            or not isinstance(row.get('name'), str)):
                        continue
                    target, name = row['target_ms'], row['name']
                    # Version 1 has no bookmark IDs. Derive one without changing the local store.
                    key = (target, name)
                    ordinal = duplicates.get(key, 0)
                    duplicates[key] = ordinal + 1
                    identity = json.dumps((self._replay, target, name, ordinal)).encode('ascii')
                    marker_id = hashlib.sha256(identity).hexdigest()
                    self._markers[marker_id] = (target, self.bookmarks.count())
                    markers.append((marker_id, target, name))
                    self.bookmarks.addItem(f'{_clock(target)} · {name}')
                    self.bookmarks.item(self.bookmarks.count() - 1).setData(Qt.ItemDataRole.UserRole, row)
            except (OSError, ValueError, TypeError) as error:
                self._show_error(error)
        self._sync_actions()
        self.bookmark_markers_changed.emit(markers)

    @staticmethod
    def _entry(data, replay):
        return data['replays'].setdefault(replay, {'bookmarks': [], 'cameras': {}})

    def _change(self, update):
        try:
            self._store.change(update)
        except (OSError, ValueError, TypeError) as error:
            self._show_error(error)
            return False
        return True

    def add_bookmark(self):
        """Prompt for a bookmark at the current applied playback position."""
        if not self.can_add_bookmark:
            return
        replay, actual, binding = self._replay, self._actual, self._binding
        camera = self._getters[0]() if self._getters[0] is not None else None
        dialog = QDialog(self.window())
        dialog.setWindowTitle(tr('添加书签'))
        form = QFormLayout(dialog)
        name = QLineEdit(_clock(actual), dialog)
        name.selectAll()
        form.addRow(tr('名称或备注：'), name)
        include_camera = QCheckBox(tr('同时保存镜头'), dialog)
        include_camera.setEnabled(camera is not None)
        form.addRow(include_camera)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        row = {'name': name.text().strip(), 'target_ms': actual}
        if include_camera.isChecked() and isinstance(camera, dict):
            row['camera'] = _payload(camera)
        if row['name'] and binding == self._binding:
            def update(data):
                bookmarks = self._entry(data, replay)['bookmarks']
                if row not in bookmarks:
                    bookmarks.append(row)
                    bookmarks.sort(key=lambda item: item.get('target_ms', 0)
                                   if isinstance(item, dict) and _valid_ms(item.get('target_ms')) else 0)
            if self._change(update):
                self._report('')
                self._reload()

    def _selected_bookmark(self):
        item = self.bookmarks.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _drop_bookmark(self):
        row, replay = self._selected_bookmark(), self._replay
        if replay is None or row is None:
            return
        def update(data):
            bookmarks = self._entry(data, replay)['bookmarks']
            if row in bookmarks:
                bookmarks.remove(row)
        if self._change(update):
            self._report('')
            self._reload()

    def jump_to_bookmark(self, marker_id):
        """Seek through review history; ignore markers from an inactive replay."""
        marker = self._markers.get(marker_id)
        if self._replay is None or marker is None:
            return
        _, row = marker
        self.bookmarks.setCurrentRow(row)
        self._jump()

    def _jump(self):
        row, replay = self._selected_bookmark(), self._replay
        if replay is None or row is None:
            return
        camera, restore = row.get('camera'), self._setters[0]
        on_done = (lambda: restore(camera)) if isinstance(camera, dict) and restore is not None else None
        self._navigate(row['target_ms'], on_done=on_done)

    def _navigate(self, target, *, back=False, on_done=None):
        binding, previous = self._binding, self._actual
        if self._seeking:
            return None

        def finish(actual):
            if binding != self._binding:
                return None
            if back and _valid_ms(actual):
                if actual == previous and actual != target:
                    self.set_position(actual)
                    self._report(tr('返回目标：{target} · 实际落点：{actual}（位置未变）').format(
                        target=_clock(target), actual=_clock(actual)))
                    return actual
                if self._history:
                    self._history.pop()
            self._record_seek(target, actual, None if back else previous)
            if on_done is not None and _valid_ms(actual):
                on_done()
            return actual

        self._seeking = True
        try:
            if self._seek_async is not None:
                self._seek_async(target, finish)
                return None
            return finish(self._seek(target))
        except (RuntimeError, ValueError, TypeError, OverflowError) as error:
            if binding == self._binding:
                self._show_error(error)
            return None
        finally:
            self._seeking = False

    def _back(self):
        if self._history:
            previous, _, _ = self._history[-1]
            self._navigate(previous, back=True)

    def _save_state(self, kind):
        replay, getter = self._replay, self._getters[kind]
        binding, actual = self._binding, self._actual
        if getter is None or self._store is None or (kind == 0 and replay is None):
            return
        try:
            value = getter()
            if value is None:
                self._report(tr('当前视图不可保存。'))
                return
            value = _payload(value)
        except (RuntimeError, ValueError, TypeError) as error:
            self._show_error(error)
            return
        name, ok = QInputDialog.getText(self, tr('保存当前设置'), tr('名称（同名则覆盖）：'))
        if ok and name.strip() and (kind == 1 or self._binding == binding):
            def update(data):
                target = self._entry(data, replay)['cameras'] if kind == 0 else data['presets']
                target[name.strip()] = {'pose': value, 'target_ms': actual} if kind == 0 else value
            if self._change(update):
                self._report(tr('已保存到本机。'))

    def _apply_state(self, kind, *, with_time=False):
        replay, setter, binding = self._replay, self._setters[kind], self._binding
        if setter is None or self._store is None or (kind == 0 and replay is None):
            return
        try:
            data = self._store.load()
            states = self._entry(data, replay)['cameras'] if kind == 0 else data['presets']
            if with_time:
                states = {name: value for name, value in states.items()
                          if isinstance(value, dict) and _valid_ms(value.get('target_ms'))
                          and isinstance(value.get('pose'), dict)}
            if not states:
                self._report(tr('没有带时间的已保存镜头。') if with_time else tr('没有已保存的项目。'))
                return
            name, ok = QInputDialog.getItem(self, tr('应用已保存的设置'), tr('名称：'), sorted(states), 0, False)
            if not ok or (kind == 0 and self._binding != binding):
                return
            value = _payload(states[name])
            target = None
            if kind == 0 and set(value) == {'pose', 'target_ms'}:
                target, value = value['target_ms'], _payload(value['pose'])
            def apply():
                try:
                    if kind == 0 and self._binding != binding:
                        return
                    applied = setter(value)
                    status = tr('已应用。') if applied else tr('当前视图不支持此设置，未应用。')
                    self._report(f'{self.status.text()} · {status}' if with_time else status)
                except (RuntimeError, ValueError, TypeError, OverflowError) as error:
                    self._show_error(error)

            if with_time:
                self._navigate(target, on_done=apply)
            else:
                apply()
        except (OSError, RuntimeError, ValueError, TypeError, OverflowError) as error:
            self._show_error(error)

    def _apply_builtin(self):
        setter = self._setters[1]
        if setter is None or not self._builtin_presets:
            return
        names = {tr(name): name for name in self._builtin_presets}
        name, ok = QInputDialog.getItem(self, tr('内置显示预设'), tr('名称：'), list(names), 0, False)
        if ok:
            try:
                applied = setter(_payload(self._builtin_presets[names[name]]))
                self._report(tr('已应用。') if applied else tr('当前视图不支持此设置，未应用。'))
            except (RuntimeError, ValueError, TypeError, OverflowError) as error:
                self._show_error(error)

    def _copy(self):
        if self._actual is None or self._replay is None:
            return
        label = f'{self._label} · ' if self._label else ''
        ref = f'{label}{_clock(self._actual)} · replay:sha256:{self._replay}@{self._actual}ms'
        context = ''.join(f' · {tr(key)}: {value}' for key, value in self._citation)
        QApplication.clipboard().setText(ref + context)
        self._report(tr('已复制当前帧引用。'))
