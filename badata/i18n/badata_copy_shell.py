"""Bilingual copy for shared toolbar, help, and viewport labels."""

COPY = {
    # Main toolbar and navigation
    '游戏回放': ('回放复盘', 'Replay Review'),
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
    '模拟战斗标签引导': ('在「战斗模拟」中打开引导。拖出标签可与单位列表并排查看。', 'Open the guide in Battle Simulator. Drag the tab out to view it beside the unit list.'),

    # Replay viewport overlays
    '摧毁待确认': ('摧毁未确认', 'Destruction unconfirmed'),
    '已毁 · 残骸未知': ('已摧毁 · 残骸未知', 'Destroyed · Wreck unknown'),
    '步兵驻军': ('步兵驻军', 'Infantry garrison'),
    '蓝': ('蓝', 'Blue'),
    '红': ('红', 'Red'),
    '选中': ('选中', 'Selected'),

    # Additional interface copy
    '系列均已隐藏。选择「恢复全部系列」。': ('系列均已隐藏。选择「恢复全部系列」。', 'All series are hidden. Select Restore All Series.'),
    '无已保存的此类对比。请在对比页选择「保存此对比」。': ('无已保存的此类对比。请在对比页选择「保存此对比」。', 'No saved comparisons of this type. Select Save This Comparison on the comparison page.'),
    '选两个不同的本国专精。通过校验可导出游戏 v6 .dek；草稿导出 JSON。游戏可能补齐默认装备。': ('选两个不同的本国专精。通过校验可导出游戏 v6 .dek；草稿导出 JSON。游戏可能补齐默认装备。', 'Choose two different national specializations. Export validated decks as game v6 .dek and drafts as JSON. The game may fill in default equipment.'),
}
