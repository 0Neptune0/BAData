"""Tactical map captions for static widgets and dynamic position labels."""
TITLE = ('战术地图', 'Tactical Map')
MAP = ('地图', 'Map')
SCENARIO = ('剧本', 'Scenario')
OBJECTIVES = ('占领区', 'Objectives')
SPAWNS = ('出生点', 'Spawn points')
LOCATE = ('定位目标', 'Locate target')
SPAWN_TYPES = {1: ('地面', 'Ground'), 2: ('水面', 'Water'),
               4: ('直升机', 'Helicopter'), 5: ('固定翼', 'Fixed-wing')}
SPAWN_LABEL = ('{side} · {kind}出生点 {number}', '{side} · {kind} spawn {number}')
SPAWN_LEGEND = (
    '蓝色 A 代表 Alpha，红色 B 代表 Bravo。G 地面，W 水面，H 直升机，F 固定翼。数字为同类出生点编号。',
    'Blue A stands for Alpha, red B for Bravo. G ground, W water, H helicopter, F fixed-wing. Numbers identify spawns of the same type.',
)
SCENARIO_HINT = (
    '金色标记显示静态占领区，不代表实时归属。切换剧本保留标绘，保存方案时不记录剧本选择。',
    'Gold zones show objective boundaries, not live ownership. Switching scenarios keeps your marks. Plans omit the scenario selection.',
)
