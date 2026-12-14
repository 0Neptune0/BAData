"""Display copy for the battle simulator, comparisons, and charts, keyed by source text."""

COPY = {
    # Battle simulator: setup, run controls, and reports.
    '单局': ('单局', 'Single battle'),
    '批量': ('批量', 'Batch'),
    '结果': ('结果', 'Results'),
    '双方': ('双方', 'Both sides'),
    '场景参数': ('场景设置', 'Scenario settings'),
    '运行批量': ('开始批量模拟', 'Run batch'),
    '设置扫描计划': ('设置距离扫描', 'Configure distance scan'),
    '先设置范围和采样方式，再确认扫描计划与试验预算。': (
        '选择扫描范围和采样方式，再核对计划和试验预算。',
        'Choose the scan range and sampling method, then review the plan and trial budget.',
    ),
    '准备就绪后，点击「开始战斗」查看模拟结果。': (
        '点击「开始战斗」运行模拟。',
        'Select Start Battle to run the simulation.',
    ),
    '拖入空位添加；拖入已有单位的一方可替换。': (
        '拖入单位以添加或替换。',
        'Drop a unit to add or replace it.',
    ),
    '该配置已加入模拟战斗': ('该配置已在模拟阵容中。', 'This configuration is already in the lineup.'),
    '机制档：Freedom Arrow（部分模拟）': ('游戏规则：Freedom Arrow（部分模拟）', 'Game rules: Freedom Arrow (partial simulation)'),
    '仅覆盖已核实且可在固定交战场景中模拟的规则。': (
        '仅模拟已核实的固定交战规则。',
        'Models only verified rules for fixed engagements.',
    ),
    '每次运行随机生成种子': ('每次运行使用新的随机种子', 'Use a new random seed for each run'),
    '每次开始战斗时生成种子；取消勾选可重跑上一场或输入其他种子。': (
        '每场生成种子；取消勾选可复用或输入种子。',
        'Generate a seed each battle. Clear to reuse or enter a seed.',
    ),
    '要复现同一结果，先恢复原报告的场景条件，再关闭随机生成并填入报告记录的种子。仅使用相同种子并不足够。': (
        '复现结果需恢复报告中的场景设置、关闭自动生成种子，并输入报告种子。',
        'Restore the reported scenario settings, turn off automatic seeds, and enter the reported seed.',
    ),
    '相对于共同基准的地面高度；直升机在该地面上方 40 米静止交战。': (
        '双方地面高度使用同一基准；直升机在本方地面上方 40 米悬停。',
        'Both sides share a height reference. Helicopters hover 40 m above local ground.',
    ),
    '开火前需要侦察到目标': ('发现目标后才开火', 'Require target detection before firing'),
    '仅用于首次接敌；开火后停止移动。0 表示原地等待。': (
        '仅在首次接敌时移动，开火即停。设为 0 则原地等待。',
        'Move only on initial contact; stop on firing. Set to 0 to wait in place.',
    ),
    '仅地面载具；静态交战不模拟移动、视野或维修。': (
        '仅适用于地面载具。静态交战不模拟移动、视野或维修。',
        'Applies only to ground vehicles. Stationary engagements do not model movement, vision, or repairs.',
    ),
    '使用游戏默认士气档位；可关闭以对比同一场交战。': (
        '使用游戏默认士气档位；关闭可对照同一场景。',
        'Uses default game morale states. Turn off to compare the same scenario.',
    ),
    '收集批量原因分析': ('收集批量诊断数据', 'Collect batch diagnostics'),
    '仅改变士气做配对验证': ('配对比较：启用与关闭士气', 'Compare morale on vs. off with paired seeds'),
    '对照配置': ('对照配置', 'Alternate setup'),
    '基准配置': ('基准配置', 'Baseline setup'),
    '配对对比只替换所选一方的改装；基准与对照使用同一组随机种子。': (
        '配对对比仅更换所选方的改装，沿用相同种子。',
        'Paired comparisons change only the selected side’s loadout and reuse the same seeds.',
    ),
    '当前场景始终运行。设置距离、时限与双方掩体后，最多可添加 9 张场景卡片。模拟场次按每个场景计。': (
        '始终运行当前场景，最多另加 9 个场景；场次按场景计算。',
        'Always runs the current scenario. Add up to 9 more; trial counts apply per scenario.',
    ),
    '胜率接近 50% 时，三档的 95% 区间半宽约为 7、3、1 个百分点。请在开跑前确定场次。': (
        '胜率约 50% 时，三档 95% 区间约为 ±7、±3、±1 个百分点。',
        'Near a 50% win rate, the presets give 95% intervals of about ±7, ±3, and ±1 percentage points.',
    ),
    'CQB 不模拟弹体飞行，不使用高程、手动掩体减伤或建筑参数；这些设置保留给原版弹体模型。': (
        'CQB 不模拟弹体飞行。高程、手动掩体减伤和建筑设置仅用于原版弹体模型。',
        'CQB omits projectile flight. Elevation, manual cover reduction, and building settings apply only to the original projectile model.',
    ),
    '本工具用步兵间水平距离恰为 0 米来表示共处同一建筑区段；这不是游戏内的触发距离。': (
        '水平距离正好为 0 米时，模拟视双方步兵同处一个建筑区段；不是游戏触发距离。',
        'At exactly 0 m horizontally, the model treats infantry as sharing a building section. Not a game trigger distance.',
    ),
    '为什么': ('战斗诊断', 'Battle diagnostics'),
    '使用此报告的原始运行条件和种子，只切换模拟模型。': (
        '沿用报告的条件和种子，切换模型。',
        'Switch the model and reuse the report’s settings and seed.',
    ),
    '本次报告阵容：{left} / {right} · 种子 {seed}': (
        '报告阵容：{left} / {right} · 种子 {seed}', 'Lineup used: {left} / {right} · Seed {seed}',
    ),
    '这是上次运行的结果 · 当前设置已修改': (
        '设置已更改。下方仍是上次运行的结果，重新运行后才会更新。',
        'Settings changed. Run again to update the results shown below.',
    ),
    '正在停止… · 已完成的结果会保留': ('正在停止…已完成的结果会保留。', 'Stopping… Completed results will be kept.'),
    '胜率按全部已完成场次计算，含未分胜负；仅代表本次游戏模拟场景。': (
        '胜率按全部完成场次计算（含未分胜负），仅适用于当前模拟场景。',
        'Win rates include all completed runs, even those with no winner. Applies only to this scenario.',
    ),
    '95% 区间只反映抽样误差，不反映模拟器与实际游戏的偏差。': (
        '95% 区间只反映抽样误差，不涵盖模拟与游戏的偏差。',
        '95% intervals cover sampling uncertainty, not differences from the game.',
    ),
    '配对区间按同一种子的胜负变化计算；各区间单独解读，未对多个场景作联合调整。': (
        '配对区间比较同种子下的胜负变化，未对多个场景作联合调整。',
        'Paired intervals measure outcome changes for the same seeds, with no adjustment across scenarios.',
    ),
    '诊断统计描述伴随现象，不单独证明因果；代表局仅供核对。': (
        '诊断显示相关性，不证明因果；代表局用于核对。',
        'Diagnostics show association, not causation. Use example runs to inspect results.',
    ),
    '同种子结果转移（基准 → 对照）': ('同种子结局变化（基准 → 对照）', 'Same-seed outcome transitions (baseline → alternate)'),

    # Distance scan: sampling plan and evidence.
    '全距离比较': ('距离扫描', 'Distance scan'),
    '自动：至少一方可交战': ('自动：至少一方具备开火条件', 'Auto: at least one side eligible to fire'),
    '自动：双方可交战': ('自动：双方均具备开火条件', 'Auto: both sides eligible to fire'),
    '自定义距离': ('自定义范围', 'Custom range'),
    '按采样点数': ('指定采样点数', 'Set number of points'),
    '按固定步长': ('指定距离步长', 'Set distance spacing'),
    '启用后先少量试验，再为需要更多证据的采样点追加试验；关闭后每点使用固定试验数。': (
        '先少量试验，再为证据不足的点加样。关闭后每点试验数固定。',
        'Starts with a few trials and adds more where evidence is thin. Turn off for fixed trials per point.',
    ),
    '固定其他场景参数；自动补入射程边界。全距离比较始终收集轻量诊断。': (
        '仅改变距离，自动采样射程边界，并收集基础诊断。',
        'Varies distance only, samples range boundaries, and collects basic diagnostics.',
    ),
    '自动查找候选优势换边': ('自动查找优势可能易手的区间', 'Find possible shifts in the win-rate lead'),
    '选择候选优势换边区间…': ('选择优势可能易手的区间…', 'Select a possible lead-reversal interval…'),
    '候选优势换边': ('优势可能易手', 'Possible lead reversal'),
    '候选优势换边：{count} 段；选择区间查看两端证据。': (
        '优势可能易手：{count} 段。选择区间查看两端证据。',
        'Possible reversals: {count}. Select an interval to see both endpoints.',
    ),
    '候选区间只表示两端观测优势方向相反，不推断区间内精确换边距离。': (
        '两端采样的领先方相反，无法确定换边位置。',
        'Sampled endpoints favor opposite sides; the reversal distance is unknown.',
    ),
    '已完成的采样点未观察到优势换边；这不排除未采样距离存在换边。': (
        '采样点未见易手，未采样距离仍可能易手。',
        'No reversal at completed sample points. Unsampled distances may differ.',
    ),
    '未启用候选优势换边查找。': ('未搜索优势可能易手的区间。', 'The scan did not search for possible lead reversals.'),
    '加密区间': ('在区间内补点', 'Sample more distances in interval'),
    '复核支持': ('复核支持两端的优势方向', 'Verification supports both endpoint leads'),
    '阴影仅标示采样点的交战资格；连线不代表已计算中间距离。95% 区间按点计算，不是全曲线置信带。': (
        '阴影标示采样点的开火资格。连线仅连接采样点，95% 区间逐点计算。',
        'Shading marks firing eligibility at sample points. Lines connect samples. 95% intervals are pointwise.',
    ),
    '自适应加样后的图表区间仅供探索，不具有固定样本的覆盖保证。': (
        '自适应加样区间仅供探索，不具备固定样本量的覆盖保证。',
        'Adaptive intervals are exploratory, without fixed-sample coverage guarantees.',
    ),
    '自适应搜索中的区间仅供探索；可用新种子独立复核。': (
        '自适应区间仅供探索；用新种子独立复核。',
        'Adaptive intervals are exploratory. Verify independently with fresh seeds.',
    ),
    '未在采样点发现满足所选模式的开火资格。': (
        '没有采样点满足所选模式的开火条件。', 'No sampled distance meets the firing eligibility criteria for this mode.',
    ),
    '配对变化': ('配对胜率变化', 'Paired win-rate change'),
    '开火但未造成掉血率': ('开火但未使对手掉血的比例', 'Runs with shots but no enemy HP loss'),
    '{side}已采样最高基准胜率：{rate:.1%} @ {distance:.12g} m': (
        '{side}在已采样距离中的最高基准胜率：{rate:.1%}（{distance:.12g} m）',
        '{side}’s highest sampled baseline win rate: {rate:.1%} at {distance:.12g} m',
    ),
    '使用批次第一颗种子重跑': ('使用批次的第一个试验种子重跑', 'Rerun with the batch’s first trial seed'),

    # Comparison workspace and saved comparisons.
    '搜索对比指标': ('搜索对比参数', 'Search comparison fields'),
    '仅差异': ('只显示差异', 'Show differences only'),
    '筛选矩阵中的参数行，不影响图表。': ('筛选参数行。', 'Filter parameter rows.'),
    '仅从本次对比中移除，可撤销。': ('从对比中移除，可撤销。', 'Remove from comparison. Can be undone.'),
    '对比页使用引导': ('对比操作引导', 'Comparison guide'),
    '尚未添加对比项。将条目拖入上方区域，或从列表选中后打开对比。': ('尚未添加对比项。可将条目拖到上方，或在列表中选中条目后打开对比。', 'Nothing to compare yet. Drag items above or select them in the list and open the comparison.'),
    '该对比页仅支持相同类型的条目': ('只能对比同类条目', 'Compare items of the same type only'),
    '该配置已在对比中': ('该配置已在当前对比中。', 'This configuration is already in the comparison.'),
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

    # Chart controls, empty states, and trajectory qualifications.
    '查看工具': ('图表工具', 'Chart tools'),
    'A/B 测差': ('A/B 测差', 'Measure A/B'),
    '启用 A/B 测差后依次选择 A 和 B；也可用方向键移动，按空格确认。再次启用可拖动已选端点。': (
        '依次选 A、B；可用方向键和空格。再次启用可拖动端点。',
        'Select A, then B. Use arrow keys and Space, or re-enable to drag endpoints.',
    ),
    'A/B 测差：请选择 B 点（终点）。': ('选择 B 点（终点）。', 'Select point B (end).'),
    'A/B 测差：请选择 A 点（起点）。': ('选择 A 点（起点）。', 'Select point A (start).'),
    '框选缩放': ('框选缩放', 'Zoom to range'),
    '正在框选：拖动选择横轴区间，或用方向键与空格选择端点。': (
        '拖动以选择横轴区间；也可用方向键移动、空格确认端点。',
        'Drag to select an X range, or use arrow keys and Space to set endpoints.',
    ),
    '正在框选：请选择区间终点。': ('选择缩放区间的终点。', 'Select the end of the zoom range.'),
    '仅恢复完整横轴范围，保留测差、锁定和系列显隐。': (
        '仅恢复横轴范围。',
        'Reset the horizontal range only.',
    ),
    '恢复完整横轴范围并显示全部系列，清除 A/B 测差与锁定读数。不更改计算参数。': (
        '恢复完整范围和全部系列，清除测差与锁定。',
        'Restore the full range and all series. Clear the measurement and lock.',
    ),
    '读数已锁定。选择「解除锁定」继续查看其他位置。': (
        '读数已锁定。选择「解除锁定」。',
        'Reading locked. Select Unlock.',
    ),
    '图表读数：点击或用空格锁定，方向键微调，Esc 解除锁定。': (
        '点击或按空格锁定；方向键微调；Esc 解锁。',
        'Click or press Space to lock; arrow keys adjust; Esc unlocks.',
    ),
    '悬停或聚焦图例可高亮；点击可筛选系列；右键可定位到对比列。': (
        '悬停或聚焦高亮系列；点击切换显隐；右键可跳到对比列。',
        'Hover or focus to highlight; click to toggle; right-click to find the comparison column.',
    ),
    '当前参数下没有可绘制数据。请调整图表参数或切换条目。': ('当前条件下没有可显示的数据。请调整图表参数或切换条目。', 'No data for these settings. Adjust the chart settings or choose another item.'),
    '此配置没有可绘制数据。请尝试切换对象或图表参数。': ('此配置没有可显示的数据。请切换条目或调整图表参数。', 'No data for this loadout. Choose another item or adjust the chart settings.'),
    '当前挂载没有适用于此图表的弹药': ('当前挂载中没有可在此图表显示的弹药。', 'No ammunition in this loadout can be shown in this chart.'),
    '横纵坐标等比例（1:1）': ('横纵轴等比例（1:1）', 'Equal X/Y scale (1:1)'),
    '菱形表示发射时的目标位置。横轴通常止于最远目标点；移动目标的飞行轨迹超出时，横轴会随之延伸。': (
        '菱形标出发射时的目标位置。若移动目标的相关轨迹超出最远标记，则横轴延伸。',
        'Diamonds mark target positions at launch. The X-axis extends if a moving-target path exceeds the farthest marker.',
    ),
    '阴影表示普通目标的发射斜距区间，含内外边界。不计发射角、锁定或弹体拦截。': (
        '阴影含普通目标发射斜距的内外边界。不计发射角、锁定或拦截。',
        'Shading includes both launch slant-range limits for standard targets. Excludes launch angle, lock-on, and interception.',
    ),
    '在阴影内悬停可按投放斜距查看散布角；不改变投放边界，也不预测落点。': (
        '在阴影内悬停，按投放斜距读散布角。不改变投放边界，不预测落点。',
        'Hover in the shading for dispersion by release slant range. No change to release limits and no impact prediction.',
    ),
    '调整发射时的平台高度；图中高差以各自发射点为零。': (
        '可调整平台发射高度。各轨迹以自身发射点为高度零点。',
        'Set platform launch altitude. Each path uses its launch point as zero height.',
    ),
    '点线为散布参考；播放沿标称轨迹。': (
        '点线示意散布；播放沿标称轨迹。',
        'Dotted lines show dispersion; playback follows the nominal path.',
    ),
    '当前弹药缺少可绘制的原版飞行轨迹；距离包线不代表飞行路径。': (
        '无可绘制的原版轨迹；距离包线不是飞行路径。',
        'No stock flight path available. The envelope shows range, not a trajectory.',
    ),

    # Additional interface copy
    '固定批次种子可复现整批试验。': ('固定批次种子可复现整批试验。', 'Set a batch seed to reproduce the batch.'),
    '静态三维交战：水平距离固定，不计地形网格或持续伤害。X 为横向，Y 从甲方指向乙方，Z 为相对基准的高度。': ('静态三维交战：水平距离固定，不计地形网格或持续伤害。X 为横向，Y 从甲方指向乙方，Z 为相对基准的高度。', 'Static 3D engagement at a fixed horizontal range, without terrain meshes or damage over time. X is lateral, Y points from A to B, and Z is height relative to the reference.'),
    '同侧相同弹药共用库存；掩体减伤手动设置。': ('同侧相同弹药共用库存；掩体减伤手动设置。', 'Each side pools matching ammo. Set cover damage reduction manually.'),
    '生命值、存活人数和士气为同刻事件结算后的状态。': ('生命值、存活人数和士气为同刻事件结算后的状态。', 'Health, survivors, and morale reflect the state after all events at that time.'),
}
