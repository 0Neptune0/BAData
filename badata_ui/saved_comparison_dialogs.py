"""Desktop actions for saving and reopening named comparisons."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QMessageBox

from badata.battle.dps_mechanics import DpsTarget
from badata.i18n.i18n import tr
from badata.catalog.saved_comparisons import load_comparisons, make_comparison, resolve_comparison, save_comparisons, source_key


def _warning(parent, text, detail=None):
    box = QMessageBox(QMessageBox.Warning, tr('已保存的对比'), text, QMessageBox.Ok, parent)
    box.setTextFormat(Qt.PlainText)
    if detail:
        box.setDetailedText(str(detail))
    box.exec()


def _read(parent, dm):
    try:
        return load_comparisons(dm.state_dir)
    except (OSError, ValueError) as error:
        _warning(parent, tr('无法读取已保存的对比。原文件未修改。'), error)
        return None


def save_dialog(dialog):
    dm = dialog.dm
    if not dialog.items:
        _warning(dialog, tr('请先添加至少一个对比项。'))
        return
    saved = _read(dialog, dm)
    if saved is None:
        return
    name, accepted = QInputDialog.getText(dialog, tr('保存此对比'), tr('对比名称'))
    name = name.strip()
    if not accepted or not name:
        return
    if name in saved and QMessageBox.question(
        dialog, tr('保存此对比'), tr('要覆盖同名对比吗？'), QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
    ) != QMessageBox.Yes:
        return
    baseline = next((i for i, item in enumerate(dialog.items) if dialog._entry_key(item) == dialog.baseline_key), None)
    saved[name] = make_comparison(dm, dialog.data_key, dialog.items, baseline, dialog.condition_state)
    try:
        save_comparisons(dm.state_dir, saved)
    except (OSError, ValueError) as error:
        _warning(dialog, tr('无法保存对比。'), error)
        return
    QMessageBox.information(dialog, tr('保存此对比'), tr('已保存。可从记录列表打开已保存的对比。'))


def open_dialog(explorer):
    dm = explorer.dm
    saved = _read(explorer, dm)
    if saved is None:
        return
    names = sorted((name for name, definition in saved.items() if definition['kind'] == explorer.data_key), key=str.casefold)
    if not names:
        _warning(explorer, tr('无已保存的此类对比。请在对比页选择「保存此对比」。'))
        return
    name, accepted = QInputDialog.getItem(explorer, tr('已保存的对比'), tr('选择要打开的对比'), names, editable=False)
    if not accepted:
        return
    definition = saved[name]
    source = definition['source']
    if source != source_key(dm):
        _warning(explorer, tr('此对比需要另一数据源。请先切换到：') + '\n' +
                 (source if source is not None else tr('原版数据')))
        return
    items, baseline, missing = resolve_comparison(dm, definition)
    if missing:
        rows = [label if options is None else tr('{label}（缺少配置选项：{options}）').format(label=label, options=options)
                for label, options in missing]
        if not items:
            _warning(explorer, tr('此对比没有可恢复的条目。'), '\n'.join(rows))
            return
        box = QMessageBox(QMessageBox.Warning, tr('已保存的对比'),
                          tr('以下条目或配置已不存在。是否只打开其余条目？'),
                          QMessageBox.Yes | QMessageBox.No, explorer)
        box.setDefaultButton(QMessageBox.No)
        box.setDetailedText('\n'.join(rows))
        if box.exec() != QMessageBox.Yes:
            return
    target = DpsTarget(**definition['dps_target'])
    if target != dm.dps_target:
        box = QMessageBox(QMessageBox.Question, tr('已保存的对比'), tr('更改全局 DPS 目标？'),
                          QMessageBox.Yes | QMessageBox.Cancel, explorer)
        box.setInformativeText(tr('打开此对比会将全局 DPS 目标改为保存时的设置。是否继续？'))
        box.button(QMessageBox.Yes).setText(tr('应用设置并打开'))
        box.button(QMessageBox.Cancel).setText(tr('取消打开'))
        box.setDefaultButton(QMessageBox.Cancel)
        if box.exec() != QMessageBox.Yes:
            return
        dm.dps_target = target
        window = explorer.window()
        window._update_dps_target_button()
        window._refresh_all_dps(blacklist_changed=False)
    explorer._show_compare(items, baseline_index=baseline, saved_conditions=definition['conditions'])
