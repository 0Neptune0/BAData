"""Bilingual compare captions, indexed by stable source strings."""

COPY = {
    # Comparison workspace and saved comparisons.
    '搜索对比指标': ('搜索对比参数', 'Search comparison fields'),
    '仅差异': ('仅显示差异', 'Differences only'),
    '筛选矩阵中的参数行，不影响图表。': ('筛选参数行。', 'Filter parameter rows.'),
    '仅从本次对比中移除，可撤销。': ('移出对比，可撤销。', 'Remove from comparison. You can undo this.'),
    '对比页使用引导': ('对比操作引导', 'Comparison guide'),
    '尚未添加对比项。将条目拖入上方区域，或从列表选中后打开对比。': ('暂无对比条目。拖入同类条目，或在列表中选择后打开对比。', 'Nothing to compare yet. Drop items of the same type here or select them in the list and open a comparison.'),
    '该对比页仅支持相同类型的条目': ('只能对比同类条目', 'Compare items of the same type only'),
    '该配置已在对比中': ('此配装已加入对比。', 'This loadout is already in the comparison.'),
    '每个对比项是一个胶囊，点击 ✕ 可从对比中移除。': ('点击 ✕ 从对比中移除，不会删除原始记录。', 'Select ✕ to remove an item from the comparison without deleting the original record.'),
    '已保存。可从记录列表打开已保存的对比。': ('对比已保存。可从列表中的「已保存的对比」重新打开。', 'Comparison saved. Reopen it from Saved comparisons in the list.'),
    '此对比需要另一数据源。请先切换到：': (
        '请先切换到此对比的数据源：',
        'Switch to this comparison’s data source first:',
    ),
    '以下条目或配置已不存在。是否只打开其余条目？': (
        '以下条目或配置已不可用。要打开其余条目吗？', 'These items or configurations are no longer available. Open the remaining items?',
    ),
    '更改全局 DPS 目标？': ('更改全局 DPS 目标？', 'Change the global DPS target?'),
    '应用设置并打开': ('应用设置并打开', 'Apply and open'),
    '取消打开': ('取消', 'Cancel'),
    '打开此对比会将全局 DPS 目标改为保存时的设置。是否继续？': (
        '此对比保存的目标与当前设置不同。打开后，其他页面的 DPS 估算也会使用保存的目标。',
        'This comparison uses a different target. Opening it will also change the target used for DPS estimates on other pages.',
    ),
    '手动输入最终掩体减伤；0% 表示不计掩体。不自动套用地形、建筑或弹药无视掩体参数。': (
        '手动输入最终掩体减伤；0% 为无减伤。',
        'Enter final cover damage reduction; 0% means no reduction.',
    ),
}
