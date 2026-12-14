"""Bilingual copy for shared toolbar, help, and viewport labels."""

COPY = {
    # Main toolbar and navigation
    '游戏回放': ('游戏回放', 'Game replay'),
    '数据分析': ('数据分析', 'Analytics'),
    '设置伤害目标、装甲、估算距离和掩体减伤': (
        '设置 DPS 估算用的目标类型、装甲、距离和掩体减伤。',
        'Set target type, armor, distance, and cover reduction for DPS.',
    ),
    '预设来自当前数据源的默认装甲；地面载具采用正面数据，括号内为单位数。': (
        '预设使用当前数据源的默认装甲；地面载具取正面。括号内是单位数。',
        'Presets use default armor from the active data source (frontal armor for ground vehicles). Counts show units per preset.',
    ),
    '应用': ('应用', 'Apply'),
    '模组目录…': ('查找模组…', 'Find mods…'),

    # In-app help and first-run tour
    '战斗操作引导': ('战斗模拟引导', 'Battle simulation guide'),
    '开始分步引导': ('开始界面引导', 'Start app tour'),
    '战斗使用引导': ('战斗模拟引导', 'Battle simulation guide'),
    '程序概览': ('界面概览', 'App overview'),
    '输入名称或 ID 快速定位条目。': ('按名称或 ID 搜索。', 'Search by name or ID.'),
    '在顶栏设置目标类型、装甲、估算距离和掩体；该设置影响 DPS 估算，不替代模拟战斗中双方各自的配置。': (
        '在顶栏设置 DPS 目标、装甲、距离和掩体减伤。战斗模拟使用自身的场景设置。',
        'Set the DPS target, armor, distance, and cover in the toolbar. Battle uses its own scenario settings.',
    ),
    '模拟战斗标签引导': ('在「模拟战斗」标签页中打开战斗模拟引导。需要同时查看单位列表时，可将标签拖出。', 'Open the battle simulation guide in the Battle Simulator tab. Drag the tab out to view it alongside the unit list.'),

    # Replay viewport overlays
    '摧毁待确认': ('摧毁待确认', 'Destruction unconfirmed'),
    '已毁 · 残骸未知': ('已毁 · 残骸未知', 'Destroyed · Wreck unknown'),
    '步兵驻军': ('步兵驻军', 'Infantry garrison'),
    '蓝': ('蓝', 'Blue'),
    '红': ('红', 'Red'),
    '选中': ('选中', 'Selected'),

    # Shared labels not already in the domain catalogs
    ' | 最大射程: ': (' | 最大射程：', ' | Maximum range: '),
    '名称': ('名称', 'Name'),
    '基础最大瞄准时间': ('基础最长瞄准时间', 'Base maximum aim time'),
    '基础最小瞄准时间': ('基础最短瞄准时间', 'Base minimum aim time'),
    '实际瞄准时间': ('实际瞄准时间', 'Effective aim time'),
    '射程': ('射程', 'Range'),
    '弹药DPS': ('弹药 DPS', 'Ammo DPS'),
    '弹药伤害/穿深': ('弹药伤害 / 穿深', 'Ammo damage / penetration'),
    '弹药射程': ('弹药射程', 'Ammo range'),
    '弹道类型': ('弹道类型', 'Trajectory type'),
    '描述': ('描述', 'Description'),
    '无数据': ('无数据', 'No data'),
    '无绑定弹药': ('未关联弹药', 'No linked ammunition'),
    '最大射程': ('最大射程', 'Maximum range'),
    '最大装填时间': ('最长装填时间', 'Maximum reload time'),
    '最大连发数': ('最大连发数', 'Maximum burst size'),
    '最小射程': ('最小射程', 'Minimum range'),
    '最小装填时间': ('最短装填时间', 'Minimum reload time'),
    '最小连发数': ('最小连发数', 'Minimum burst size'),
    '武器攻击距离': ('武器攻击距离', 'Weapon range'),
    '武器攻击距离图': ('武器攻击距离图', 'Weapon range chart'),
    '瞄准时间覆盖(最大)': ('覆盖值：最长瞄准时间', 'Aim time override (maximum)'),
    '瞄准时间覆盖(最小)': ('覆盖值：最短瞄准时间', 'Aim time override (minimum)'),
    '移动射击': ('移动射击', 'Fire on the move'),
    '类别': ('类别', 'Category'),
    '飞行预设': ('飞行预设', 'Flight preset'),
    '保存场景': ('保存场景', 'Save scenario'),
    '取消编辑': ('取消编辑', 'Cancel editing'),
    '开始时选择扫描范围和采样方式。每个距离点固定使用当前场景的其他参数。': (
        '扫描只改变距离；开始时选择范围和采样方式。',
        'Only distance varies. Choose the range and sampling method at the start.',
    ),
    '扫描结果': ('扫描结果', 'Scan results'),
    '撤销场景更改': ('撤销场景更改', 'Undo scenario change'),
    '移除单位': ('移除单位', 'Remove unit'),
    '编辑场景': ('编辑场景', 'Edit scenario'),
    '高级设置': ('高级设置', 'Advanced settings'),
    '胜率': ('胜率', 'Win rate'),
    '距离扫描': ('距离扫描', 'Distance scan'),
    '场景': ('场景', 'Scenario'),
    '开启': ('开启', 'On'),
    '有': ('有', 'Yes'),

    # Additional interface copy
    '系列均已隐藏。选择「恢复全部系列」。': ('系列均已隐藏。选择「恢复全部系列」。', 'All series are hidden. Select Restore All Series.'),
    '无已保存的此类对比。请在对比页选择「保存此对比」。': ('无已保存的此类对比。请在对比页选择「保存此对比」。', 'No saved comparisons of this type. Select Save This Comparison on the comparison page.'),
    '选两个不同的本国专精。通过校验可导出游戏 v6 .dek；草稿导出 JSON。游戏可能补齐默认装备。': ('选两个不同的本国专精。通过校验可导出游戏 v6 .dek；草稿导出 JSON。游戏可能补齐默认装备。', 'Choose two different national specializations. Export validated decks as game v6 .dek and drafts as JSON. The game may fill in default equipment.'),
}
