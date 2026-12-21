import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)
from badata.i18n.i18n import get_language, tr


def _t(zh, en):
    return en if get_language() == 'en' else zh


def _normalize(value):
    value = re.sub(r'\s*\+\s*', '+', value.casefold())
    for glyph, alias in (('pageup', r'page\s*up|上翻页'), ('pagedown', r'page\s*down|下翻页'),
                         ('←', r'\bleft\b|左方向键?|左键|向左'), ('→', r'\bright\b|右方向键?|右键|向右'),
                         ('↑', r'\bup\b|上方向键?|上键|向上'), ('↓', r'\bdown\b|下方向键?|下键|向下'),
                         ('space', '空格键?'), ('enter', 'return|回车键?'), ('esc', 'escape|退出键')):
        value = re.sub(alias, glyph, value)
    return value


def _shortcuts():
    return [
        (_t('主窗口与资料', 'Main window and catalog'), [
            ('F1', _t('主窗口打开帮助', 'Open help from the main window')),
            ('← / →', _t('工作标签栏获焦时切换标签或定位分组', 'Move through tabs and groups when the task bar has focus')),
            ('Enter / Space', _t('工作标签栏上展开或收起选中的分组', 'Expand or collapse the selected group in the task bar')),
            ('Ctrl+K', _t('全局搜索，Enter 打开选中结果。编辑框、数值框、下拉框获焦或弹出菜单、模态窗口开启时停用',
                          'Global search, Enter opens selection. Inactive in editors, spin boxes, combo boxes, menus and modal dialogs')),
            ('Ctrl+F', _t('资料页和资料卡聚焦列表搜索框。对比页搜索指标，空对比页选择条目',
                          'Focus search in the catalog or beside a dossier. In comparisons, find a metric or choose the first record')),
            ('Ctrl+Shift+C', _t('在资料列表或搜索框中对比已选条目，在单位详情右侧对比当前配装',
                                'Compare selected records from the list or search box, or compare the active loadout from the unit pane')),
            (_t('Ctrl+单击 / Shift+单击', 'Ctrl+Click / Shift+Click'),
             _t('逐项或连续多选并保留列表，松开修饰键后按 Enter 打开当前资料卡',
                'Select individual records or a range. Release the modifier and press Enter for the current record')),
            ('↑ / ↓', _t('资料卡左侧列表中移动并预览，按 Enter 打开对应标签',
                         'Move through the list beside a dossier to preview records. Press Enter to open the selected tab')),
            ('Alt+← / Alt+→', _t('资料页后退或前进', 'Go back or forward in the catalog')),
            ('Ctrl+C', _t('对比矩阵、弹药表复制所选单元格', 'Copy selected cells in comparison and ammunition tables')),
            ('Enter', _t('首页列表、资料列表和关联表格打开当前条目',
                         'Open the current item in home lists, catalog lists or linked tables')),
            ('← / →', _t('设置页分段选择器切换选项', 'Change segmented options in Settings')),
        ]),
        (_t('卡组与战斗模拟', 'Decks and simulation'), [
            ('Ctrl+Z / Ctrl+Y', _t('图卡、卡片表或候选表获焦时撤销或重做卡组编辑',
                                   'Undo or redo while the card grid, card table or candidate table has focus')),
            ('Enter', _t('图卡上编辑所选卡片，空位跳到候选表。问题列表定位对应卡片或分类',
                         'Edit a selected card in the grid or focus candidates from an empty slot. Locate a card or category from an issue')),
            ('Enter', _t('在卡片差异表编辑当前卡片，或预览添加参考卡组独有的卡片',
                         'In Card differences, edit the current card or preview adding a reference-only card')),
            ('← ↑ ↓ → · Enter', _t('在多单位对战表中选择已完成的格子，按 Enter 复现该格首局',
                                   'Select a completed cell in Unit Matchups, then press Enter to replay its first trial')),
            ('← / → · Home / End', _t('二维交战进度条获焦时逐帧查看，或跳至开头、结尾',
                                      'On the 2D battle slider, step through event frames or jump to either end')),
        ]),
        (_t('战术地图', 'Tactical Map'), [
            (_t('滚轮 · 左键单击', 'Wheel · Left click'),
             _t('缩放、按当前工具取点', 'Zoom or pick a point with the selected tool')),
            (_t('左键拖动', 'Left drag'), _t('二维地图平移', 'Pan the 2D map')),
            (_t('左键拖动 · 右键拖动 · 右键双击', 'Left drag · Right drag · Right double-click'),
             _t('三维地图旋转、平移、重置镜头', 'Orbit, pan or reset the 3D camera')),
            ('Ctrl+Z', _t('撤销上一步地图操作，编辑框内保留文字撤销', 'Undo a map edit, or undo text inside an editor')),
            ('Ctrl+S', _t('保存战术方案，编辑框获焦时停用', 'Save the tactical plan outside text editors')),
        ]),
        (_t('回放 · 焦点在播放区时生效', 'Replay · Focus the player'), [
            ('Space', _t('播放或暂停，按钮获焦时操作按钮', 'Play or pause, or press the focused button')),
            ('← / →', _t('普通回放切换检查点，FA 可精确跳转时前后 5 秒', 'Checkpoints in stock replays, ±5 s with exact FA seeking')),
            ('Shift+← / Shift+→', _t('前后 10 秒，无记录流时取可用检查点', 'Jump ±10 s, or to an available checkpoint without a stream')),
            ('Page Up / Page Down', _t('前后检查点，进度滑块获焦时由滑块处理', 'Previous or next checkpoint, except on the focused slider')),
            ('← / → · Enter', _t('阵亡柱图获焦时切换选段、跳转', 'On loss chart, select a segment and jump')),
            ('Ctrl+F · Enter', _t('打开单位搜索，Enter 选中首项', 'Find a unit, Enter selects the first result')),
            ('Enter', _t('关联单位、事件、书签列表激活当前行', 'Activate a linked unit, event or bookmark row')),
            ('B', _t('可用时在当前时刻添加书签', 'Add a bookmark at the current time when available')),
            ('M', _t('战术地图两点测距', 'Measure distance between points on the tactical map')),
            ('L', _t('战术地图通视分析', 'Check line of sight on the tactical map')),
            ('↑ / ↓', _t('交战分析中选择上一条或下一条实录', 'Select the previous or next engagement record')),
            ('Home', _t('查看全图，保留播放时间', 'View the full map without changing playback time')),
            ('Alt', _t('三维视口按住临时展开标签', 'Hold over the 3D view to reveal labels')),
            ('F11', _t('切换三维全屏', 'Toggle 3D fullscreen')),
            ('Tab / Shift+Tab', _t('沉浸全屏唤出播放条并移动焦点', 'Show immersive controls and move focus')),
            ('Esc', _t('退出全屏或当前工具，取消循环、跟随、选择或收起窄侧栏', 'Exit fullscreen or the active tool, cancel loop, following or selection, or close narrow drawer')),
        ]),
        (_t('图表 · 焦点在对应图表或图例时生效', 'Charts · Focus the chart or legend'), [
            ('← / → · Home / End', _t('折线图移动读数光标或到两端', 'Move the line chart cursor or go to either end')),
            ('Shift+← / Shift+→', _t('折线图按横轴范围的 10% 移动光标', 'Move the line chart cursor by 10% of the horizontal range')),
            ('Space / Enter · Esc', _t('锁定读数或确认测差端点，Esc 取消或解锁', 'Lock a reading or confirm an endpoint, Esc cancels or unlocks')),
            ('← ↑ ↓ → · Home / End · Space / Enter', _t('图例移动、首尾定位或切换系列', 'Move through the legend, jump to ends or toggle a series')),
            ('← / → · Home / End', _t('战斗时间线、距离扫描和结果条选择相邻或首尾项', 'Move through battle timeline, distance scan or outcome bars')),
            ('← ↑ ↓ → · Home / End', _t('在多单位对战表中移动或跳到首尾格', 'Navigate Unit Matchups or jump to a corner')),
            ('Esc', _t('扫描图取消框选，战斗结果图取消筛选', 'Cancel scan selection or clear battle outcome filter')),
            ('Enter · ← ↑ ↓ → · Esc', _t('弹道图开始检查、移动检查点或退出检查', 'Inspect a trajectory, move the inspection point or exit')),
            ('Home / End', _t('弹道滑条定位起点或终点', 'Jump to either end of the trajectory slider')),
        ]),
        (_t('引导和通用操作', 'Tours and common controls'), [
            ('← / ↑ · → / ↓', _t('引导中上一步或下一步', 'Previous or next tour step')),
            ('Enter / Esc', _t('引导中执行当前按钮或退出', 'Activate the current tour button or exit')),
            ('Tab / Shift+Tab', _t('顺向或逆向切换焦点', 'Move focus forward or backward')),
            ('Space · Enter / Esc', _t('操作焦点按钮或勾选框，执行对话框默认操作或取消', 'Press buttons or toggle checkboxes, accept or dismiss a dialog')),
            ('Ctrl+A / Ctrl+C / Ctrl+X / Ctrl+V', _t('文本框全选、复制、剪切或粘贴', 'Select all, copy, cut or paste text')),
            ('Ctrl+Z / Ctrl+Y', _t('编辑框内撤销或重做文字修改', 'Undo or redo edits in text fields')),
        ]),
    ]


class HelpPage(QWidget):
    """帮助页面：分模块介绍程序功能，帮助用户快速了解并使用各项能力。"""

    back_requested = Signal()
    tour_requested = Signal()
    battle_tour_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.detach_pinned = True

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 18)
        root.setSpacing(12)

        top_row = QHBoxLayout()
        back_btn = QPushButton("\u2190 " + tr("返回"))
        back_btn.clicked.connect(self.back_requested.emit)
        back_btn.setProperty('orbit', 'plain')
        top_row.addWidget(back_btn)
        self.heading = QLabel(tr("使用帮助"))
        self.heading.setProperty('orbit', 'title')
        top_row.addWidget(self.heading)
        code = QLabel('13  /  MANUAL')
        code.setProperty('orbit', 'mono')
        top_row.addWidget(code)
        top_row.addStretch()
        root.addLayout(top_row)

        intro = QLabel(tr("从下方选择分步引导，或查阅各功能的用法。可随时按 F1 或点击右上角的“?”返回帮助。"))
        intro.setWordWrap(True)
        intro.setProperty('orbit', 'meta')
        root.addWidget(intro)

        tour_row = QHBoxLayout()
        tour_btn = QPushButton(tr("开始分步引导"))
        tour_btn.setProperty('orbit', 'primary')
        tour_btn.clicked.connect(self.tour_requested.emit)
        tour_row.addWidget(tour_btn)
        battle_tour_btn = QPushButton(tr("战斗使用引导"))
        battle_tour_btn.clicked.connect(self.battle_tour_requested.emit)
        tour_row.addWidget(battle_tour_btn)
        tour_row.addStretch()
        root.addLayout(tour_row)

        query = self._shortcut_query = QLineEdit()
        query.setPlaceholderText(_t('搜索快捷键或功能，如 Ctrl+K、回放、测距', 'Find a shortcut or action, e.g. Ctrl+K, replay, distance'))
        query.setAccessibleName(_t('快捷键检索', 'Find shortcuts'))
        query.setClearButtonEnabled(True)
        filter_bar = QFrame()
        filter_bar.setProperty('orbit', 'strip')
        filters = QHBoxLayout(filter_bar)
        category = self._category = QComboBox()
        category.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        category.setMinimumContentsLength(13)
        category.setAccessibleName(_t('帮助分类', 'Help section'))
        category.addItem(_t('全部帮助', 'All help'))
        filters.addWidget(category)
        filters.addWidget(query, 1)
        root.addWidget(filter_bar)
        scroll = self._scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.shortcut_groups = []
        for heading, entries in _shortcuts():
            category.addItem(heading)
            group = QGroupBox(heading)
            column = QVBoxLayout(group)
            if heading.startswith(('回放', 'Replay')):
                note = QLabel(_t('编辑框、列表、下拉框和标签栏优先处理本控件的按键。',
                                 'Editors, lists, selectors and tabs retain their own keys.'))
                note.setWordWrap(True)
                column.addWidget(note)
            rows = []
            for key, action in entries:
                line = QWidget()
                row = QHBoxLayout(line)
                row.setContentsMargins(0, 1, 0, 1)
                cap = QFrame()
                cap.setProperty('orbit', 'strip')
                box = QHBoxLayout(cap)
                box.setContentsMargins(8, 4, 8, 4)
                keys = QLabel(key)
                keys.setProperty('orbit', 'mono')
                keys.setAlignment(Qt.AlignCenter)
                box.addWidget(keys)
                text = QLabel(action)
                for label in (keys, text):
                    label.setWordWrap(True)
                    label.setTextFormat(Qt.PlainText)
                    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
                row.addWidget(cap, 3)
                row.addWidget(text, 8)
                column.addWidget(line)
                rows.append((line, _normalize(f'{heading} {key} {action}')))
            self.shortcut_groups.append((group, rows))
            layout.addWidget(group)
        empty = QLabel(_t('没有匹配的快捷键。', 'No matching shortcuts.'))
        empty.hide()
        layout.addWidget(empty)
        category.addItem(_t('功能说明', 'Feature guide'))
        manuals = []
        for heading, lines in self._sections():
            group = QGroupBox(heading)
            manuals.append(group)
            group_layout = QVBoxLayout(group)
            label = QLabel()
            label.setWordWrap(True)
            label.setTextFormat(Qt.RichText)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            label.setText("".join(f"• {line}<br>" for line in lines))
            group_layout.addWidget(label)
            layout.addWidget(group)
        layout.addStretch()
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        def filter_keys(*_):
            terms = _normalize(query.text()).split()
            scope = category.currentIndex()
            found = False
            for index, (group, rows) in enumerate(self.shortcut_groups, 1):
                visible = False
                for line, content in rows:
                    match = all((re.search(r'\b' + term + r'\b', content) is not None
                                 if len(term) == 1 and term.isascii() and term.isalpha() else term in content)
                                for term in terms)
                    match = match and scope in (0, index)
                    line.setVisible(match)
                    visible |= match
                group.setVisible(visible)
                found |= visible
            empty.setVisible(not found and scope != category.count() - 1)
            for group in manuals:
                group.setVisible(scope in (0, category.count() - 1) and not terms)
            scroll.verticalScrollBar().setValue(0)

        query.textChanged.connect(filter_keys)

        def change_section(index):
            guide = index == category.count() - 1
            query.clear()
            query.setEnabled(not guide)
            filter_keys()

        category.currentIndexChanged.connect(change_section)

    def focus_shortcuts(self):
        self._category.setCurrentIndex(0)
        self._shortcut_query.clear()
        self._scroll.verticalScrollBar().setValue(0)
        self._shortcut_query.setFocus()

    @staticmethod
    def _sections():
        """返回按当前语言显示的章节和要点。"""
        return [
            (_t('首页与单位', 'Home and unit catalog'), [
                _t('从首页打开最近单位、回放、常用卡组和收藏。按 Ctrl+K 搜索、收藏、固定或设置别名。',
                   'Reopen recent units, replays, decks and favorites from Home. Use Ctrl+K to search, favorite, pin or set aliases.'),
                _t('点击侧栏的资料、推演、复盘可折叠或展开分组。窄窗口用编号操作，悬停图标查看名称。点击左上角 BA DATA 返回首页。',
                   'Click a heading or its number to collapse or expand a section. Hover over icons for names. Click BA DATA to return home.'),
                _t('右键点击侧栏的单位、武器、弹药、战斗模拟、卡组编辑、回放复盘或数据分析，可在独立窗口打开或移回工作区。',
                   'Right-click Units, Weapons, Ammunition, Battle, Deck Editor, Replays or Analytics to detach a tool or return it to the workspace.'),
                _t('点击顶部标签切换页面，在组内拖动标签可排序。点击资料、推演或复盘可折叠该组，当前页面保持打开。点 × 关闭资料卡、多单位对战表或地图，常驻工具只隐藏标签并保留工作状态。',
                   'Select a tab to switch pages. Drag tabs within a group to reorder them. Click Library, Planning or Review to collapse a group while keeping the current page open. × closes dossiers, Unit Matchups and maps. It hides permanent tools and keeps your work.'),
                _t('把标签拖出栏外或右键标签可在独立窗口打开。点原标签可唤起窗口。点 ↙、关闭独立窗口、点击“移回工作区”或将该按钮拖回顶部都能归位。',
                   'Drag a tab out or right-click it to detach. Click its tab to show the window. Use ↙, close the window, click Return to workspace or drag that button back to the bar to dock it.'),
                _t('从侧栏打开全宽列表，单击条目或按 Enter 查看资料卡。同一条目复用已有标签。左侧保留筛选和多选，右侧显示资料卡。拖动分隔线可调整列表宽度，三类资料分别记忆。',
                   'Open a full catalog from the sidebar. Click a record or press Enter to open or reuse its tab. Filters and selections stay on the left, with the dossier on the right. Drag the divider to save a width for each catalog.'),
                _t('按 Ctrl+F 聚焦列表搜索框。左侧搜索、方向键和多选会更新详情区预览。预览中的单位配装修改不会保存。点当前标签可回到原条目。',
                   'Press Ctrl+F to search. Searching, moving with arrow keys or selecting multiple records updates the preview. Unit loadout changes in previews are temporary. Click the current tab to return to its original record.'),
                _t('从预览跳到关联资料时，会先打开正在预览的资料卡。按 Alt+← 返回来源，按 Alt+→ 前进。点左上方的返回按钮，可回到保留原筛选和滚动位置的全宽列表。',
                   'Following a link from a preview opens its dossier first. Use Alt+← to return or Alt+→ to go forward. The top-left button returns to the full catalog with its original filters and scroll position.'),
                _t('成功切换数据源后会关闭旧资料卡、对比、多单位对战表和地图。关闭地图、切换数据源或退出时，若有尚未保存的标绘或部署，会先请求确认。',
                   'Switching sources closes dossiers, comparisons, Unit Matchups and maps after the new source loads. Unsaved map edits prompt for confirmation before closing, changing source or quitting.'),
                _t('在单位切换图卡或表格，用组合筛选保存默认配装条件。在单位资料卡点“单位配装”，或在资料列表选中单位后点“调整配装”，切换 A、B 比较读数。',
                   'Choose Cards or Table in Units. Save default-loadout rules in Advanced filters. Open Loadout in the dossier or select a unit and click Loadout in the catalog to compare A/B setups.'),
                _t('武器和弹药默认显示图卡。全宽列表和资料卡左侧都能切换图卡或列表，两类资料分别记忆。武器图卡显示弹匣容量和适配弹种数，按 DPS 排序时改为显示对应 DPS 和弹种数。',
                   'Weapons and Ammunition default to Cards. Switch between Cards and List in the catalog or beside a dossier. Each catalog remembers its view. Weapon cards show magazine size and ammo type count. Sorting by DPS replaces magazine size with the selected DPS value.'),
                _t('弹药图卡显示基础伤害和最大基础射程。射程取地面、低空和高空三者中的最大值。',
                   'Ammunition cards show base damage and the longest base range against ground, low-altitude or high-altitude targets.'),
                _t('在单位对比页打开性能图表，添加配装雷达图。',
                   'In unit comparison, open performance charts and add a loadout radar chart.'),
            ]),
            (_t('卡组图卡与对比', 'Deck cards and comparison'), [
                _t('拖动图卡排序。将候选单位拖到空位可添加，拖到已有卡片上可预览替换。用“复制卡片”和“粘贴卡片”复用配装。',
                   'Drag cards to reorder them. Drop a candidate on empty space to add it or on a card to preview replacement. Copy card and Paste card reuse a loadout.'),
                _t('“卡组分析”显示能力覆盖和点数分布。“卡组对比”可选择 .dek 或 .json 作为基准，两套卡组均按当前数据源重算。',
                   'Deck Analysis shows coverage and point allocation. Compare decks accepts a .dek or .json baseline and recalculates both decks with the active data.'),
            ]),
            (_t('图表工作台与性能分析', 'Chart Workspace and Performance Analysis'), [
                _t('数据对比中的「性能图表」也可在工作台按名称选择。原有对比图沿用各自的参数控件，可从「⋯」导出 PNG。',
                   'Choose any Performance chart from Data Comparison by name in Chart Workspace. Original comparison charts keep their own controls and support PNG export via ⋯.'),
                _t('从「复盘」打开图表工作台，点 ＋ 添加条目，或从资料列表拖入。资料卡的「性能分析」会带入当前条目。单对象图使用首项。',
                   'Open Chart Workspace under Review. Add records with + or drag from the library. Performance Analysis starts with the current dossier. Single-record plots use the first entry.'),
                _t('把单位拖入武器或弹药图可指定目标。在单位图中按住 Shift 拖入对手。将适配弹药拖入武器图可切换弹种。目标使用默认配装。',
                   'Drop a unit on a weapon or ammunition plot to set the target. Shift-drop on a unit plot to set the opponent. Drop compatible ammunition on a weapon to switch rounds. Targets use default loadouts.'),
                _t('单击锁定读数，Shift 单击设置测量起点。滚轮或横向拖动缩放，右键重置。单击图例隐藏序列，双击只看该序列。点「⋯」导出图片和数据。',
                   'Click to pin readings, Shift-click to measure changes. Scroll or drag horizontally to zoom. Right-click to reset. Click a legend item to hide a series or double-click to isolate it. Export from ⋯.'),
                _t('DATA 表示配置值，CALC 表示计算值，EST 表示估算值，SIM 表示模拟样本。模拟图需手动启动。多单位对战表的「查看热力图」可直接使用已有结果。',
                   'DATA shows configured values, CALC calculated values, EST estimates and SIM simulation samples. Start simulations manually. Heatmap in Unit Matchups uses existing results.'),
            ]),
            (_t('回放复盘与数据来源', 'Replay Review and data sources'), [
                _t('选择「打开回放…」，直接打开 .replay.zip 文件，无需解压。选择「查看全图」可恢复全图视角，播放位置保持不变。',
                   'Select Open replay… and choose a .replay.zip file without extracting it. View full map restores the overview without changing playback time.'),
                _t('在单位详情中选择「设为时间基准」，再移动时间轴，查看当前记录与基准的差值。选择「清除时间基准」结束对比。',
                   'In unit details, select Set time baseline and move the timeline to compare records. Select Clear time baseline to finish.'),
                _t('记录来自回放，配置来自游戏或模组。插值补充相邻记录之间的画面。弹药余量和侦察关系可能是估算值，不能作为命中或发现目标的证据。',
                   'Records come from the replay. Configuration comes from the game or mod. Interpolation fills gaps between samples. Estimated ammunition and spotting data cannot confirm hits or detections.'),
            ]),
            (_t('跨局统计与热力图', 'Across matches and heatmaps'), [
                _t('先在数据分析的回放资料库导入并筛选本地回放，再到跨局统计选择玩家、版本和场次。个人战绩可回看对局，单位实战可定位首次观测。',
                   'Import and filter local replays in Analytics → Library. In Across matches, choose a player, version and match count. Open a match from Personal record or seek to first sighting in Unit performance.'),
                _t('在热力图选定场景和指标后点击“生成热力图”。悬停查看样本数，点击网格回看样本。交战区域按开火事件统计，首次观测仅可近似部署位置。',
                   'Choose a scene and metric in Heatmap, then click Generate heatmap. Hover for counts or click a cell to replay a sample. Engagements count shots. First sightings only approximate deployments.'),
            ]),
            (_t('战术地图与版本变化', 'Tactical Map and version history'), [
                _t('从首页或推演分组打开战术地图。选择本机原版地图后，可测距、估算通视、部署单位和保存方案。路径与区域取点后需点“完成标绘”。',
                   'Open Tactical Map from Home or Planning. Choose a local stock map to measure, estimate sight, place units and save plans. Finish routes and areas with Finish shape.'),
                _t('2D 视图按地图实际尺寸显示原版小地图。小地图不可用时显示地形。打开以地形为底图的方案时，会核对地形和地图边界，保留原坐标。',
                   'The 2D view uses the local minimap at the scene’s world dimensions, or terrain tiles if the image cannot be verified. Plans drawn on tiles keep their world coordinates after checks against the same terrain and current map bounds.'),
                _t('在「剧本」中选择原版多人布局。切换至 Freedom Arrow 数据后，可选择当前地图支持的模组剧本。在 2D 和 3D 视图中可独立开关「占领区」和「出生点」，用「定位目标」跳转。金色标记显示静态占领区，不代表实时归属。蓝色 A 和红色 B 分别表示 Alpha 和 Bravo。切换剧本保留标绘，方案不保存剧本选择。',
                   'Select a scenario. Freedom Arrow scenarios appear only when its data is active. Toggle objectives and spawns independently in 2D or 3D. Use Locate target to jump to a marker. Gold zones show boundaries, not live ownership. Blue A and red B indicate Alpha and Bravo. Switching scenarios keeps your marks. Plans omit the scenario selection.'),
                _t('通视按两端离地 1.5 米、初始建筑和无烟幕估算。建筑遮挡使用本机原版地图中第 11 层的有效非触发碰撞盒。无法核实的数据会显示“未知”。',
                   'Sight is estimated at 1.5 m above ground at both ends, with intact buildings and no smoke. Buildings use verified non-trigger box colliders on layer 11 of local stock maps. Unverified results are marked unknown.'),
                _t('用 2D / 3D 切换视图。缺少地形瓦片时禁用 3D。进入 3D 后先显示地形，再按本机可用资源加载与回放共用的原版道路、桥梁、完好建筑、水面、树木和灌木。',
                   'Switch with 2D / 3D. Missing terrain tiles disable 3D. Terrain appears first. Available local replay assets then supply roads, bridges, intact buildings, water, trees and shrubs.'),
                _t('进度条显示当前加载阶段。地形瓦片、植被实例和可分批读取的建筑显示已处理数量与总数。最后依次装配地表、建筑和植被。总量未知时显示忙碌提示。地形就绪后即可操作，装配期间可能短暂停顿。若部分资源不可用，悬停状态文字查看原因。',
                   'The progress bar shows the current stage, with counts for terrain tiles, vegetation instances and building batches when available. The final stage assembles surfaces, buildings and vegetation. A busy indicator appears for work without a known total. You can use the map once terrain is ready. Controls may pause briefly during assembly. Hover over the status for missing resource details.'),
                _t('在“三维图层”中可切换静态水面、植被、林地视野影响区、高程着色和镜头方位与缩放提示。默认沿用回放配色。',
                   'Use 3D layers to toggle static water, vegetation, the forest visibility mask, elevation tint and camera heading and zoom. The map uses replay colors by default.'),
                _t('漫游植被随镜头加载。若只有“局部植被样本”，战术地图会自动显示该样本，样本以外的空白不代表没有树木。',
                   'Roaming vegetation loads as you move the camera. When only a local vegetation sample is available, the map shows it automatically. Areas beyond the sample may still contain trees.'),
                _t('静态场景不含草地、回放单位或战损。标绘以投影叠加，缺少高程处会略去标绘。',
                   'The scene excludes grass, replay units and battle damage. Projected marks are omitted where elevation data is missing.'),
                _t('更新游戏或模组前，在“复盘 → 版本变化”保存当前快照。更新后选择参考快照，按表或当前卡组筛选。单位详情的“版本历史”会自动筛选关联变化。',
                   'Save a snapshot in Version history before updating the game or mod. After updating, choose the reference and filter by table or current deck. History in unit details filters by linked unit.'),
            ]),
            (tr("模拟战斗"), [
                _t('从单位列表拖到「多单位对战表」标签上，停留至页面切换，再拖入甲方添加一行，或拖入乙方添加一列。拖入会保留已有单位。需要调整朝向或掩体时，选择「＋ 选择单位与配装」。',
                   'Drag a unit over the Unit Matchups tab until it opens. Drop on A to append a row or B to append a column. Use + Add loadout to set facing or cover.'),
                _t('在多单位对战表中，甲方每个单位都会与乙方每个单位分别交战。设置每格场次后，选择「开始模拟」。选择已完成的格子复现首局，在二维交战中播放或单步查看发射、拦截与生命变化。',
                   'In Unit Matchups, each unit on side A fights each unit on side B separately. Set trials per cell and select Run simulation. Choose a finished cell to replay trial one. In 2D battle, play or step through launches, interceptions and HP changes.'),
                _t('① 从单位资料卡将配装送入战斗模拟，或从推演分组直接打开多单位对战表。',
                   '① Send a loadout from unit details to Battle, or open Unit Matchups from Planning.'),
                tr("② 配置场景：检查改装、受击方向、掩体、高程和水平交战距离；步兵可选择进驻建筑。"),
                tr("③ 运行与复现：点击“开始战斗”；要复现本场，保持其他条件不变，取消“每场随机”，使用摘要中显示的种子。"),
                tr("④ 阅读结果：摘要显示结局、生命和弹药，时间线列出发射、命中、近炸、拦截、减员和士气等事件。这是静止地面交战估算，不是游戏录像回放。"),
            ]),
            (tr("DPS 目标"), [
                tr("在顶栏设置目标类型、装甲、估算距离和掩体；该设置影响 DPS 估算，不替代模拟战斗中双方各自的配置。"),
            ]),
            (tr("程序概览"), [
                tr("本程序用于浏览、检索并对比单位、武器与弹药数据。"),
                _t('通过侧栏切换工具。单位占用整个工作区，点击图卡或表格行打开独立的详情任务。',
                   'Switch tools from the sidebar. The catalog fills the workspace. Select a card or table row to open its own unit task.'),
            ]),
            (tr("检索与排序"), [
                tr("左侧面板可按国家、类别、类型筛选，并可按名称或 DPS 排序。"),
                tr("在搜索框输入名称或 ID 可快速定位条目。"),
            ]),
            (tr("详情视图"), [
                tr("点击列表条目，右侧显示核心属性、武器炮塔、装甲、机动、传感器、能力等参数。"),
                tr("详情中的武器 / 弹药等链接可直接跳转到对应条目。"),
            ]),
            (tr("装备配置"), [
                tr("在“装备配置选项”里选择或切换改装项，会即时更新武器、装甲、机动、传感器、能力、DPS 与单位价格。"),
            ]),
            (tr("弹药性能图表"), [
                _t('「弹药伤害与距离」可在「纵轴显示」中切换伤害倍率或伤害数值。', 'In Ammunition damage by distance, switch the vertical axis between damage multiplier and damage.'),
                tr("可调整抗穿 / 抗破装甲，并用鼠标悬停查看各距离的数值。"),
            ]),
            (tr("对比功能"), [
                _t('在资料列表或资料卡点“对比”，在右侧切换多个对比页。把同类条目拖到对比区，或直接搜索添加。拖动分隔线可调整宽度。',
                   'Click Compare in a catalog or dossier. Switch between comparisons on the right, drag matching records into the panel or search to add them. Drag the divider to resize.'),
                _t('单位资料卡右侧打开对比时，单击左侧另一单位只更新中间详情，保留右侧对比项、基准和原单位配装。预览配装仅供试用。按 Enter 或点中间的“打开资料卡”可打开所选单位的资料卡。',
                   'With a comparison open, click a different unit on the left to preview it in the middle. The comparison, baseline and original loadout stay in place. Preview loadouts are temporary. Press Enter or click Open dossier to open the selected unit.'),
                tr("点击对比项胶囊上的 ✕ 可从对比中移除。"),
                tr("在列菜单中切换配置、添加副本或设为基准。"),
                tr("单位对比页的条件状态可选择雷达开启、直升机低空和森林中；条件视野归入传感器参数，条件速度与加速度归入机动参数。"),
                _t('选择飞行单位后，可添加「转弯半径与速度」「180° 转弯时间与速度」和「转弯轨迹」。对比页的三张图共用速度设置。', 'For aircraft, add Turn radius by speed, 180° turn time by speed and Turning arcs. The three comparison charts share a speed setting.'),
                _t('「不同单位的击杀发数」适用于非步兵单位。选择或拖入弹药，设置交战距离和命中位置。', 'Rounds to kill by unit supports non-infantry units. Select or drop a round, then set distance and impact side.'),
                _t('打开「性能图表」，选择「＋ 添加图表」。收起图表或切换布局时会保留打开的图表。', 'Open Performance charts and select + Add chart. Collapsing charts or switching layouts keeps charts open.'),
            ]),
            (tr("拖出独立页面"), [
                _t('拖到所有窗口外再松开，单位会打开顶部详情标签，武器和弹药会打开独立资料卡窗口。',
                   'Drag outside all windows and release. Units open in top tabs, weapons and ammunition open in separate windows.'),
                _t('从武器或弹药独立资料卡窗口顶部拖动把手，可将该条目加入对应的对比区。',
                   'Drag the handle from a separate weapon or ammunition detail window into the matching comparison panel.'),
            ]),
            (tr("外观与背景"), [
                _t('顶栏可切换日间和夜间。系统设置可选跟随系统、强调色、信息密度、字号、资料列表默认视图和界面语言。',
                   'Toggle day or night in the header. Settings includes system theme, accent, density, font size, catalog view and language.'),
                tr("可加载背景图片，并用“背景尺寸与位置”的适应方式与滑条自由调整大小与位置；卡片会半透明以透出背景。"),
            ]),
            (tr("弹药黑名单"), [
                tr("可将某弹药加入黑名单，使其不参与 DPS 计算。"),
            ]),
        ]
