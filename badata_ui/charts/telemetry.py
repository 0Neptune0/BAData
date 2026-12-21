"""Numerical series for dossiers, comparisons and the chart workspace."""
from dataclasses import dataclass, field, replace
from math import ceil, cos, sin, tau, sqrt
from bisect import bisect_right
from collections import defaultdict

from badata.battle.armor_mechanics import armor_for_ammo
from badata.battle.battle_fa_contact import cap_spotting_distance
from badata.battle.battle_simulation import configured_battle_unit, simulate_battle, BattlePreparationCache
from badata.battle.combat_mechanics import firing_cycle
from badata.battle.dps_mechanics import DpsTarget, battle_armor_settings, dps_damage, dps_from_damage
from badata.battle.trajectory_preview import ballistic_missile_preview, direct_preview, guided_game_preview, dispersion_slopes
from badata.catalog.configuration import effective_aim_times
from badata_ui.catalog.impact import _penetration
from badata_ui.catalog.presentation import get_unit_type_name, loadout_dps
from badata_ui.catalog.readings import name_of, mount_quantities
from badata_ui.catalog.unit.profiles import profile, local as L, METRICS

from .catalog import TITLES, GROUPS, TABLES

SIM = {5, 6, 10, 14}
FIELDS = dict(METRICS, burst=('爆发 DPS', 'Burst DPS'), sustained=('持续 DPS', 'Sustained DPS'),
              stealth=('隐蔽能力', 'Stealth'), slots=('载员容量', 'Seats'))
AMMO_FIELDS = {'GroundRange': ('对地射程 m','Ground range m'), 'PenetrationAtGroundRange': ('远端穿深','Far penetration'),
               'MuzzleVelocity': ('初速 m/s','Velocity m/s'), 'Damage': ('基础伤害','Damage'),
               'SupplyCost': ('补给消耗','Supply cost'), 'HealthAOERadius': ('杀伤半径 m','Radius m')}
DIST = ('距离 m', 'Range m')
TIME = ('时间 s', 'Time s')
HIT = ('单发伤害', 'Damage per hit')
KILL = ('击杀发数', 'Rounds to kill')


@dataclass
class Plot:
    kind: str
    x: str = ''
    y: str = ''
    source: str = 'CALC'
    note: str = ''
    series: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    columns: list = field(default_factory=list)
    labels: dict = field(default_factory=dict)
    domain: str = ''

    def add(self, title, coords):
        points = list(coords)
        if any(y is not None for x, y, *_ in points):
            self.series.append((title, points))


def axis(limit, n=40):
    return [limit * i / n for i in range(n+1)]


def unit_target(dm, uid, face, distance, cover):
    opts = dm.get_default_unit_options(uid)
    u = dm.get_effective_unit(uid, opts)
    a = dm.get_unit_armor(uid, opts)
    kind = {2:'infantry', 4:'vehicle', 8:'helicopter'}.get(u.get('Type'))
    if not kind or not a:
        raise ValueError(L('目标缺少可用的防护数据。', 'Target armor unavailable.'))
    generic = a.get('ArmorValue') or (0 if kind == 'infantry' else None)
    return DpsTarget(kind, generic, a.get('KinArmor'+face) or 0, a.get('HeatArmor'+face) or 0,
                     distance, cover), a.get('MaxHealthPoints') or u.get('MaxHealthPoints'), a


def shot_time(cycle, index):
    mags, within = divmod(index, cycle.magazine)
    bursts = within // cycle.shots_per_burst
    return mags*cycle.sustained + bursts*cycle.burst_interval + (within-bursts)*cycle.shot_interval


def schedule(cycle, aim, seconds, stock=None):
    if cycle.sustained <= 0:
        return []
    if (stock is None or stock>50000) and aim+shot_time(cycle,50000)<=seconds:
        raise ValueError(L('超过 50,000 个发射事件，请缩短图表时长。','Over 50,000 shots. Choose a shorter duration.'))
    times = []
    for i in range(min(int(stock) if stock is not None else 50000, 50000)):
        t = aim + shot_time(cycle, i)
        if t > seconds:
            break
        times.append(t)
    return times


class Analysis:
    def __init__(self, dm, entries, params, cancel, progress):
        self.dm, self.entries, self.p = dm, entries, params
        self.cancel, self.progress = cancel, progress
        self.records = [r for r, opts in entries]
        self.settings = battle_armor_settings(dm)
        self.rules = dm.unit_common_configs.get('BattleSystemSettings', {}).get('fields', {})
        self.d = params['distance']
        self.end = params['seconds']
        self.target = replace(dm.dps_target, distance=self.d)
        self.health = params['hp']
        self.plates = {}
        if params['target'] is not None:
            self.target, hp, self.plates = unit_target(dm, params['target'], params['face'], self.d,
                                                     self.target.cover_reduction)
            self.health = hp or 0
        if params['armor_override']:
            self.target = DpsTarget('vehicle', None, params['ke'], params['heat'], self.d,
                                    self.target.cover_reduction)
            self.plates = {}
        self.paths = {}

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError

    def run(self, idx):
        self.check()
        if not self.entries:
            raise ValueError(L('拖入条目或从列表添加。','Drop an item or add one from the list.'))
        if idx in SIM:
            return self.simulation(idx)
        if idx < 15:
            return self.unit(idx)
        if idx < 26:
            return self.weapon(idx)
        return self.ammo(idx)

    def ceiling(self, a):
        return a.get('LowAltRange' if self.target.kind == 'helicopter' else 'GroundRange') or 0

    def damage(self, a, d, armor=None, target=None):
        t = target or self.target
        if armor is not None:
            t = replace(t, armor=None, kinetic=armor, chemical=armor, kind='vehicle')
        elif target is None and a.get('TopArmorAttack') and self.plates and t.armor is None:
            t = replace(t, kinetic=self.plates.get('KinArmorTop') or 0, chemical=self.plates.get('HeatArmorTop') or 0)
        limit = a.get('LowAltRange' if t.kind == 'helicopter' else 'GroundRange') or 0
        if limit <= 0 or d < (a.get('MinimalRange') or 0) or d > limit or a.get('Damage') is None:
            return None
        result = dps_damage(a, t, self.settings, distance=d, max_range=limit)
        return None if result.unsupported_target else result

    def flight(self, a, d):
        key = (a['Id'], d)
        if key not in self.paths:
            kind = a.get('TrajectoryType')
            path = None
            maximum = self.ceiling(a) or max(a.get(key) or 0 for key in ('GroundRange','LowAltRange','HighAltRange'))
            if d > 0 and (a.get('MinimalRange') or 0) <= d <= maximum:
                if kind == 10 and self.rules.get('G') is not None:
                    path = direct_preview(d, 0, a.get('MuzzleVelocity') or 0, self.rules['G'])
                elif kind in (100,110,120,200):
                    path, _ = guided_game_preview(a, self.rules, d, 0, effective_range=maximum)
                elif kind == 300:
                    path = ballistic_missile_preview(
                        d, self.rules.get('BALLISTIC_MISSILES_APOAPSIS') or 0,
                        muzzle_speed=a.get('MuzzleVelocity') or 0, acceleration=a.get('Acceleration') or 0,
                        max_speed=a.get('MaxSpeed') or 0, burn_time=a.get('BurnTime') or 0)
            self.paths[key] = path
        return self.paths[key]

    def metrics(self, u, options, keys):
        row = profile(self.dm, u['Id'], options)
        if {'burst','sustained'}.intersection(keys):
            row['burst'], row['sustained'] = loadout_dps(u['Id'], options, self.dm)
        return row

    def peers(self, idx):
        x = 'cost' if idx == 3 else self.p['x']
        y = self.p['y']
        keys = list(FIELDS) if idx == 2 else [x, y]
        dm = self.dm
        u, opts = self.entries[0]
        current = self.metrics(u, opts, keys)
        group = get_unit_type_name(u)
        data = []
        scope=self.p['scope']
        if scope=='specialization':
            rows=dm.raw_data.get('SpecializationAvailabilities',())
            specs={row.get('SpecializationId') for row in rows if row.get('UnitId')==u['Id']}
            specs.discard(None)
            peers={row.get('UnitId') for row in rows if row.get('SpecializationId') in specs}
        for v in dm.id_maps['Units'].values():
            self.check()
            if scope=='specialization' and v['Id'] not in peers:
                continue
            if scope != 'all' and get_unit_type_name(v) != group:
                continue
            if scope == 'nation' and v.get('CountryId') != u.get('CountryId'):
                continue
            row = self.metrics(v, dm.get_default_unit_options(v['Id']), keys)
            if scope == 'cost' and (not current['cost'] or row['cost'] is None or
                                   abs(row['cost']-current['cost']) > current['cost']*.2):
                continue
            data.append((v, row))
        note = L('参照组使用默认配装。DPS 使用全局目标。','Default loadout peers. DPS uses the global target.')
        if idx == 2:
            g = Plot('bars', y='P / 100', note=note)
            for v, selection in self.entries:
                row = self.metrics(v, selection, keys)
                values = []
                for k in keys:
                    pop = [r[k] for _, r in data if r[k] is not None]
                    val = row[k]
                    if pop and val is not None and len(set(pop))>1:
                        rank = 100*(sum(b < val for b in pop)+.5*pop.count(val))/len(pop)
                        values.append((L(*FIELDS[k]), rank, f'n={len(pop)} · {val:g}'))
                g.add(name_of(v), values)
            return g
        g = Plot('scatter', L(*FIELDS[x]), L(*FIELDS[y]), note=note+L(' 菱形表示当前选择。',' Diamonds mark selections.'))
        points = [(r[x],r[y],name_of(v),v['Id']) for v,r in data if r[x] is not None and r[y] is not None]
        g.add(f'{group if self.p["scope"]!="all" else L("全部","All")} · {len(points)}', points)
        if idx == 3:
            frontier = []
            for point in sorted(points, key=lambda pt:(pt[0],-pt[1])):
                if not frontier or point[1] > frontier[-1][1]:
                    frontier.append(point)
            g.add(L('性能前沿','Frontier'), frontier)
        for v, selection in self.entries:
            row = self.metrics(v, selection, keys)
            if row[x] is not None:
                g.add(name_of(v), [(row[x],row[y],name_of(v),v['Id'])])
        return g


    def unit(self, idx):
        if idx <= 3:
            return self.peers(idx)
        dm = self.dm
        g = Plot('bars')
        for unit, opts in self.entries:
            self.check()
            uid = unit['Id']
            title = name_of(unit)
            effective = dm.get_effective_unit(unit, opts)
            if idx == 4:
                g.kind, g.source = 'polar', 'DATA'
                plates = dm.get_unit_armor(uid, opts)
                for key, label in (('KinArmor','KE'), ('HeatArmor','HEAT')):
                    g.add(title+' · '+label, [(L(zh,side),plates.get(key+side)) for side,zh in
                          [('Front','正面'),('Sides','侧面'),('Rear','后方'),('Top','顶部')]])
                g.note = L('方向分区，半径表示防护值。顶部单列。','Discrete armor sectors. Roof listed separately.')
            elif idx == 7:
                key = self.p['y']
                g.kind, g.y = 'waterfall', L(*FIELDS[key])
                base = dm.get_default_unit_options(uid)
                def value(items):
                    return self.metrics(unit, items, [key])[key]
                start = value(base)
                points = [(L('默认','Default'),start)]
                old, new = {o['Id']:o for o in base}, {o['Id']:o for o in opts}
                for mod in dm.get_unit_modifications(uid):
                    ids = {o['Id'] for o in dm.get_modification_options(mod['Id'])}
                    if ids & old.keys() == ids & new.keys():
                        continue
                    for oid in ids:
                        old.pop(oid,None)
                    old.update({k:v for k,v in new.items() if k in ids})
                    points.append((name_of(mod),value(list(old.values()))))
                g.add(title, points+[(L('当前','Current'),value(opts))])
                g.note = L('按改装栏顺序逐项替换，悬停查看各阶段数值。','Replaced in slot order. Hover for each stage total.')
            elif idx in (8,9,13):
                pairs = (dm.get_unit_weapons_and_ammo_all if idx==9 else dm.get_unit_weapons_and_ammo)(effective['Id'], opts)
                for pair in pairs:
                    w,a = pair.get('weapon'),pair.get('ammo')
                    if not w or not a:
                        continue
                    label = f'{title} / {name_of(w)} · {name_of(a)}'
                    qty = pair.get('quantity',1)
                    if idx == 9:
                        g.kind, g.x, g.domain, g.source = 'interval', L(*DIST), 'distance','DATA'
                        for key, caption in [('GroundRange',L('地','G')),('LowAltRange',L('低','L')),('HighAltRange',L('高','H'))]:
                            if (a.get(key) or 0)>0:
                                g.add(label+' · '+caption, [(a.get('MinimalRange') or 0, a[key])])
                        g.note = L('全部挂载弹种的基础射程，未计遮挡与库存。','Base ranges of all mounted rounds. Ignores cover and stock.')
                        continue
                    cycle = firing_cycle(w)
                    g.kind = 'stack'
                    if idx == 8:
                        g.x,g.y,g.domain = L(*DIST),'DPS','distance'
                        def output(d):
                            damage = self.damage(a,d)
                            return qty*dps_from_damage(cycle,damage)[1] if damage else None
                        g.add(label,[(d,output(d)) for d in axis(self.p['range'])])
                        g.note = L('按当前首选弹种持续射击，未计命中率。','Sustained fire with preferred rounds, before misses.')
                    elif a.get('SupplyCost') is not None and cycle.sustained>0:
                        g.x,g.y,g.domain = L(*TIME),L('补给点数','Supply points'),'time'
                        times = schedule(cycle,sum(effective_aim_times(w,a))/2,self.end)
                        g.add(label,[(t,bisect_right(times,t)*qty*a['SupplyCost']) for t in axis(self.end,80)])
                        g.note = L('按首选弹种不停射击的累计需求，不受初始库存限制。','Cumulative demand under continuous fire, independent of initial stock.')
            elif idx == 11:
                g.kind,g.x,g.y,g.source = 'line', L('目标隐蔽系数','Target stealth factor'),L('发现距离 m','Detection m'),'EST'
                sensor = dm.get_unit_sensor(uid,opts)
                for key, band in [('OpticsGround','G'),('OpticsLowAltitude','L'),('OpticsHighAltitude','H')]:
                    v = sensor.get(key)
                    if v:
                        g.add(title+' · '+band,[(s,cap_spotting_distance(sensor.get('OpticsGround') or 0,v*s,dm.battle_rules.spotting_caps,
                                                                      target_airborne=band!='G')) for s in axis(2)])
                g.note = L('无遮挡估算 · G 地面 / L 低空 / H 高空','Open sight estimate · G ground / L low / H high')
            elif idx == 12:
                m = dm.get_unit_mobility(uid,opts)
                g.source = 'DATA'
                g.y = L('速度（配置值）','Speed (game units)')
                g.note = L('各路况速度上限，未假定加速过程。','Configured speed limits, without assumed acceleration.')
                v = dm.id_maps.get('FlyPresets',{}).get(m.get('FlyPresetId'),{})
                speeds=[(L('越野','Off-road'),m.get('MaxCrossCountrySpeed')),
                        (L('公路','Road'),m.get('MaxSpeedRoad')),(L('倒车','Reverse'),m.get('MaxSpeedReverse')),
                        (L('水上','Water'),m.get('MaxSpeedWater')),(L('飞行','Flight'),v.get('MaxSpeed'))]
                if self.p['mobility']=='limit':
                    g.add(title,speeds)
                else:
                    travel=self.p['mobility']=='travel'
                    g.kind,g.domain,g.x,g.source='line','time',L(*TIME),'EST'
                    g.y=L('行驶距离（游戏单位）','Distance (game units)') if travel else L('速度（配置值）','Speed (game units)')
                    g.note=L('从静止匀加速至速度上限，仅用原始配置值，不计转向与地形。','From rest at constant acceleration to the speed limit. Raw values, no terrain or turning.')
                    for j,(road,limit) in enumerate(speeds):
                        acc=(v if j==4 else m).get('Acceleration')
                        if not limit or not acc or min(acc,limit)<=0:
                            continue
                        points=[]
                        for t in axis(self.end):
                            run=min(t,limit/acc)
                            points.append((t,acc*run*run/2+limit*(t-run) if travel else acc*run))
                        g.add(title+' · '+road,points)
        return g

    def simulation(self,idx):
        dm,p = self.dm,self.p
        def prepare(entry,face):
            u,opts = entry
            return configured_battle_unit(dm,u,opts,face,0)
        left = [prepare(entry,'Front') for entry in (self.entries if idx==14 else self.entries[:1])]
        foes = p['foes'] or ([p['target']] if p['target'] is not None else [])
        if not foes and idx == 14:
            right = [prepare(e,p['face']) for e in self.entries]
        elif foes:
            right = [prepare((dm.id_maps['Units'][uid],dm.get_default_unit_options(uid)),p['face']) for uid in foes]
        else:
            raise ValueError(L('请选择对手单位。','Choose an opponent.'))
        ranges = axis(p['range'],10) if idx==5 else [self.d]
        n = 1 if idx==10 else p['trials']
        total = len(left)*len(right)*len(ranges)*n
        if total>20000:
            raise ValueError(L('超过 20,000 场，请减少单位或场次。','Reduce units or trials to stay within 20,000 battles.'))
        g = Plot('line',source='SIM',note=L('每组','Trials')+f' {n} · SEED {p["seed"]} · {self.end} s')
        if idx==14:
            g.kind='grid'
            g.columns=[v.name for v in right]
            g.y=L('甲方胜率 %','A wins %')
        elif idx==5:
            g.note+=L(' · 甲方胜率悬停显示 95% Wilson 区间',' · Hover A for 95% Wilson intervals')
        completed=0
        for a in left:
            cells=[]
            for b in right:
                cache = BattlePreparationCache()
                wins,losses,draws=[],[],[]
                for d in ranges:
                    dead=[[],[]]
                    tally=[0,0]
                    paths={}
                    for k in range(n):
                        self.check()
                        r=simulate_battle(a,b,d,self.end,self.settings,seed=p['seed']+k,
                                          preparation_cache=cache,path_cache=paths,record_timeline=idx==10)
                        if r.winner in (0,1):
                            tally[r.winner]+=1
                        for side in range(2):
                            if r.health[side]<=0:
                                dead[side].append(r.defeat_times[side] if r.defeat_times[side] is not None else r.time)
                        completed+=1
                        if completed%5==0:
                            self.progress(completed,total)
                    rate=tally[0]/n
                    z=1.96
                    center=(rate+z*z/(2*n))/(1+z*z/n)
                    width=z*sqrt(rate*(1-rate)/n+z*z/(4*n*n))/(1+z*z/n)
                    wins.append((d,100*rate,f'95% CI {100*max(0,center-width):.1f}–{100*min(1,center+width):.1f}%'))
                    losses.append((d,100*tally[1]/n))
                    draws.append((d,100*(n-sum(tally))/n))
                if idx==14:
                    cells.append(rate*100)
                elif idx==5:
                    g.x,g.y,g.domain=L(*DIST),'%','distance'
                    g.add('A · '+a.name,wins)
                    g.add('B · '+b.name,losses)
                    g.add(L('未决','Draw'),draws)
                else:
                    g.x,g.domain=L(*TIME),'time'
                    g.kind='step'
                    for j,u in enumerate((a,b)):
                        label='AB'[j]+' · '+u.name
                        if idx==6:
                            g.y=L('存活率 %','Alive %')
                            deaths=sorted(dead[j])
                            median=deaths[ceil(n/2)-1] if len(deaths)>=ceil(n/2) else None
                            mid=f'{median:.1f} s' if median is not None else f'>{self.end} s'
                            times=sorted({0,self.end,*deaths,*(t for t in (5,10,30) if t<self.end)})
                            g.add(label+' · P50 '+mid,[(t,100*(n-bisect_right(deaths,t))/n) for t in times])
                        else:
                            g.y=L('生命值 / 压力','HP / stress')
                            g.add(label+' HP',[(0,u.health)]+[(s.time,s.health[j],', '.join(e.kind for e in s.events)) for s in r.steps]+[(r.time,r.health[j])])
                            g.add(label+' '+L('压力','Stress'),[(s.time,s.stress[j]) for s in r.steps])
            if idx==14:
                g.rows.append((a.name,cells))
        return g

    def rounds(self,w):
        ids = dict.fromkeys(r.get('AmmunitionId') for r in self.dm.get_weapon_ammunitions(w['Id']))
        store = self.dm.id_maps['Ammunitions']
        return [store[i] for i in ids if i in store]

    def heat(self,idx,rounds,w=None):
        limit=self.p['range']
        g=Plot('grid',L(*DIST),L('防护值','Armor'),domain='distance')
        g.columns=axis(limit,16)
        if idx==20:
            g.labels={i+1:name_of(a) for i,a in enumerate(rounds)}
        mode={19:self.p['output'],20:self.p['optimize'],27:'shots'}[idx]
        metric={'dps':'DPS','time':L('击杀时间 s（不含飞行）','Time to kill s (excl. flight)'),
                'hit':L(*HIT),'cost':L('击杀补给','Kill cost'),'shots':L(*KILL)}[mode]
        g.note=L('载具 · 抗穿与抗破取相同值 · ','Vehicle · equal KE/HEAT · ')+metric
        if idx==20:
            g.note+=' · '+L('悬停查看弹种，不代表游戏自动选弹。','Hover for the round. Not game selection logic.')
        cycle=firing_cycle(w) if w else None
        for armor in reversed(axis(self.p['armor'],10)):
            self.check()
            cells=[]
            for d in g.columns:
                values=[]
                for i,a in enumerate(rounds):
                    hit=self.damage(a,d,armor)
                    if hit is None:
                        continue
                    if mode=='hit':
                        v=hit.effective
                    elif mode=='dps':
                        if cycle.sustained<=0:
                            continue
                        v=dps_from_damage(cycle,hit)[1]
                    else:
                        if hit.effective<=0 or self.health<=0:
                            continue
                        count=ceil(self.health/hit.effective)
                        v=count
                        if mode=='time':
                            if cycle.sustained<=0:
                                continue
                            v=sum(effective_aim_times(w,a))/2+shot_time(cycle,count-1)
                        elif mode=='cost':
                            if a.get('SupplyCost') is None:
                                continue
                            v=count*a['SupplyCost']
                    if idx!=20 or hit.effective>0:
                        values.append((v,i))
                if values:
                    select=min if mode in ('time','cost','shots') else max
                    v,i=select(values,key=lambda t:t[0])
                    cells.append(i+1 if idx==20 else v)
                else:
                    cells.append(None)
            g.rows.append((f'{armor:g}',cells))
        return g


    def weapon(self,idx):
        p=self.p
        g=Plot('bars', source='EST')
        for wi,w in enumerate(self.records):
            self.check()
            rounds=self.rounds(w)
            selected=next((a for a in rounds if a['Id']==p['ammo']),None)
            if idx==20:
                return self.heat(idx,rounds,w)
            if not rounds:
                continue
            a=selected or rounds[0]
            if idx==19:
                chart=self.heat(idx,[a],w)
                chart.note=name_of(a)+' · '+chart.note
                return chart
            label=name_of(w)+' / '+name_of(a)
            cycle=firing_cycle(w)
            aim=sum(effective_aim_times(w,a))/2
            stock=p['stock'] or None
            if wi==0 and p['carrier'] is not None and idx in (15,16,17,18,22,25):
                stock=mount_quantities(self.dm,w['Id'],p['carrier']).get(a['Id'])
                if stock is None:
                    g.note=L('该平台缺少此弹种的备弹记录。请切换平台或手动设置备弹。','No allocation for this round. Change platform or enter stock manually.')
                    continue
            if idx==24:
                g.source='DATA'
                g.y=L('记录备弹量','Recorded allocation')
                rows=[]
                for carrier in self.dm.get_weapon_units(w['Id']):
                    uid=carrier['Id']
                    v=mount_quantities(self.dm,w['Id'],uid).get(a['Id'])
                    if v is not None:
                        rows.append((name_of(carrier),v,f'#{uid}'))
                g.add(label,sorted(rows,key=lambda v:-v[1]))
                continue
            if cycle.sustained<=0:
                continue
            times=schedule(cycle,aim,self.end,stock) if idx in (15,16,17,22,25) else []
            hit=self.damage(a,self.d)
            dmg=hit.effective if hit else None
            if idx in (15,17,22):
                g.x,g.domain=L(*TIME),'time'
                g.kind='step'
                if idx==22:
                    if stock is None:
                        g.note=L('请选择挂载平台或输入备弹量。','Choose a carrier or enter a stock count.')
                        continue
                    g.y=L('剩余备弹','Rounds left')
                    g.add(label,[(0,stock)]+[(t,stock-i-1) for i,t in enumerate(times)]+[(self.end,stock-len(times))])
                elif dmg is not None:
                    g.note=L('按发射时刻计伤，假定全部命中，不含飞行时间。','Damage at launch, assuming all hits. Flight excluded.')
                    if idx==15:
                        g.y=L('累计伤害','Damage')
                        g.add(label,[(0,0)]+[(t,(i+1)*dmg) for i,t in enumerate(times)]+[(self.end,len(times)*dmg)])
                    else:
                        window=p['window']
                        g.y=f'{window} s DPS'
                        ticks=sorted({0,self.end,*times,*(t+window for t in times if t+window<=self.end)})
                        g.add(label,[(t,dmg*(bisect_right(times,t)-bisect_right(times,t-window))/window) for t in ticks])
            elif idx==16:
                g.kind,g.x,g.domain='interval',L(*TIME),'time'
                g.add(label+' · '+L('瞄准','Aim'),[(0,min(self.end,aim))])
                gaps,reloads=[],[]
                for i,t in enumerate(times):
                    if i+1==len(times) and stock is not None and len(times)==stock:
                        break
                    pos=i%cycle.magazine+1
                    end=min(self.end,t+cycle.gap_after(pos))
                    (reloads if pos==cycle.magazine else gaps).append((t,end))
                g.add(L('发射','Fire'),[(t,t) for t in times])
                g.add(L('射击间隔','Gaps'),gaps)
                g.add(L('换匣等待','Reload gate'),reloads)
                path=self.flight(a,self.d)
                if path and path.seconds is not None:
                    g.add(L('在飞','In flight'),[(t,t+path.seconds) for t in times])
                    g.add(L('理论到达','Arrival'),[(t+path.seconds,t+path.seconds) for t in times])
            elif idx==18:
                g.x,g.y,g.domain=L(*DIST),L('击杀时间 s','Time to kill s'),'distance'
                g.kind='step'
                g.note=L('计入瞄准与装填，假定全部命中。','Includes aim and reload, assuming hits.')+L(
                    ' 含飞行时间。' if p['flight'] else ' 未计飞行时间。',
                    ' Includes flight.' if p['flight'] else ' Excludes flight.')
                points=[]
                for d in axis(p['range']):
                    self.check()
                    shot=self.damage(a,d)
                    val=None
                    reason=L('超出射程或目标不适用','Out of range or unsupported')
                    if shot and shot.effective<=0:
                        reason=L('无有效伤害','No effective damage')
                    elif shot and self.health>0:
                        count=ceil(self.health/shot.effective)
                        if stock is not None and count>stock:
                            reason=L('备弹不足','Insufficient stock')
                        else:
                            reason=f'× {count}'
                            val=aim+shot_time(cycle,count-1)
                            if p['flight']:
                                path=self.flight(a,d)
                                if path is None or path.seconds is None:
                                    reason,val=L('无飞行时间','Flight time missing'),None
                                else:
                                    val+=path.seconds
                    points.append((d,val,reason))
                g.add(label,points)
            elif idx==21:
                g.y=L('首个弹匣周期 s','First magazine cycle s')
                parts=[(L('瞄准','Aim'),aim),(L('发间','Shot gaps'),cycle.shot_gaps*cycle.shot_interval),
                       (L('连射间','Burst gaps'),cycle.burst_gaps*cycle.burst_interval),
                       (L('换匣等待','Reload gate'),max(cycle.reload,cycle.last_gate))]
                g.add(label,[(name,t,f'{t/(aim+cycle.sustained):.1%}') for name,t in parts])
            elif idx==23:
                path=self.flight(a,self.d)
                g.y=L('首发响应 s','First impact s')
                g.kind,g.x,g.domain='interval',L(*TIME),'time'
                g.add(label+' · '+L('瞄准','Aim'),[(0,aim)])
                if path and path.seconds is not None:
                    g.add(L('飞行','Flight'),[(aim,aim+path.seconds)])
                else:
                    g.note=L('缺少飞行时间，仅显示瞄准阶段。','Flight unavailable. Aim only.')
            elif idx==25 and dmg is not None:
                g.y=L('累计伤害变化','Damage delta')
                g.note=L('每次只将一个参数增加 10%，其他条件不变。','One input increased by 10% at a time.')
                base=dmg*len(times)
                rows=[]
                for title,delay,cy,d in [(L('距离','Distance'),aim,cycle,self.d*1.1),
                                         (L('瞄准','Aim'),aim*1.1,cycle,self.d),
                                         (L('装填','Reload'),aim,replace(cycle,reload=cycle.reload*1.1),self.d),
                                         (L('射击间隔','Shot gap'),aim,replace(cycle,shot_interval=cycle.shot_interval*1.1),self.d)]:
                    if cy.shot_interval!=cycle.shot_interval and cy.magazine%cy.shots_per_burst:
                        cy=replace(cy,last_gate=cy.shot_interval)
                    shot=self.damage(a,d)
                    rows.append((title,(shot.effective if shot else 0)*len(schedule(cy,delay,self.end,stock))-base))
                g.add(label,rows)
        return g

    def ammo(self,idx):
        g=Plot('line')
        p=self.p
        if idx==27:
            return self.heat(idx,self.records[:1])
        if idx==33:
            g.kind,g.y='bars',L('伤害 / 补给点','Damage per supply point')
        if idx==34:
            g.kind='grid'
            g.columns=[L('步兵','Infantry'),L('轻型','Light'),L('重型','Heavy'),L('直升机','Helicopter')]
            g.note=L('单发伤害 · 载具防护取上限的 10% / 80%，步兵与直升机无甲。','Damage per hit · vehicle armor 10% / 80% of ceiling. Unarmored infantry and helicopters.')
        if idx==36:
            x,y=p['ax'],p['ay']
            g.kind,g.x,g.y,g.source='bubble',L(*AMMO_FIELDS[x]),L(*AMMO_FIELDS[y]),'DATA'
            g.note=L('气泡面积按基础伤害缩放，按弹道类型分组。','Bubble area scales with base damage. Grouped by trajectory type.')
            groups=defaultdict(list)
            for a in self.dm.id_maps['Ammunitions'].values():
                if a.get(x) is not None and a.get(y) is not None:
                    groups[a.get('TrajectoryType')].append((a[x],a[y],name_of(a),a['Id'],a.get('Damage') or 0))
            for k,points in groups.items():
                g.add(f'TYPE {k}',points)
            for a in self.records:
                if a.get(x) is not None:
                    g.add(name_of(a),[(a[x],a.get(y),name_of(a),a['Id'],a.get('Damage') or 0)])
            return g
        for a in self.records:
            self.check()
            title=name_of(a)
            damage=self.damage(a,self.d)
            if idx==26:
                g.x,g.y,g.domain=L(*DIST),L('穿透余量','Margin'),'distance'
                side='Top' if a.get('TopArmorAttack') else p['face']
                t=self.target
                plate=t.armor if t.armor is not None else armor_for_ammo(a,self.plates.get('KinArmor'+side,t.kinetic),
                                                                        self.plates.get('HeatArmor'+side,t.chemical))
                if plate is not None:
                    points=[]
                    for d in axis(p['range'],80):
                        pen=_penetration(a,d) if self.damage(a,d) else None
                        points.append((d,None if pen is None else pen-plate))
                    g.add(title,points)
            elif idx==28:
                g.kind,g.source,g.y='bars','DATA',L('半径 m','Radius m')
                g.note=L('配置边界，不推算半径内的伤害衰减。','Configured boundaries only. No assumed falloff.')
                g.add(title,[(L('杀伤','Damage'),a.get('HealthAOERadius')),
                             (L('压制','Stress'),a.get('StressAOERadius')),(L('烟幕','Smoke'),a.get('SmokeRadius'))])
            elif idx in (29,30,31):
                g.source='EST'
                g.note=L('水平发射，静止等高目标。仅显示有时间采样的弹道。','Level launch at a stationary target. Timed paths only.')
                if idx==29:
                    g.x,g.y,g.domain=L(*DIST),L('飞行时间 s','Flight time s'),'distance'
                    points=[]
                    for d in axis(p['range']):
                        self.check()
                        path=self.flight(a,d)
                        points.append((d,path.seconds if path else None))
                    g.add(title,points)
                else:
                    path=self.flight(a,self.d)
                    if not path or not path.times:
                        continue
                    g.x,g.domain=L(*TIME),'time'
                    g.y='m/s'
                    if idx==31:
                        g.kind='tracks'
                        g.y=''
                        for label,values in [(L('高度 m','Altitude m'),[pt[1] for pt in path.points]),
                                             (L('距离 m','Distance m'),[pt[0] for pt in path.points]),
                                             (L('余距 m','Remaining m'),[abs(self.d-pt[0]) for pt in path.points])]:
                            g.add(title+' · '+label,zip(path.times,values))
                    g.add(title+' · m/s',zip(path.times,path.speeds))
            elif idx==32:
                g.kind,g.x,g.y,g.source='ellipse',L('横向 m','Lateral m'),L('纵向 m','Vertical m'),'EST'
                g.note=L('未修正的几何散布参考椭圆，不表示落点概率。','Unmodified geometric spread ellipse, not a probability contour.')
                h,v=dispersion_slopes(a,self.d)
                if (h or v) and self.d:
                    g.add(title,[(h*self.d*cos(t),v*self.d*sin(t)) for t in axis(tau,120)])
            elif idx==33 and damage and (a.get('SupplyCost') or 0)>0:
                cost=a['SupplyCost']
                total=ceil(self.health/damage.effective)*cost if damage.effective>0 and self.health>0 else None
                detail=L('单发补给','Supply per round')+f' {cost:g}'
                if total is not None:
                    detail+=' · '+L('击杀补给','Supply per kill')+f' {total:g}'
                g.add(title,[(title,damage.effective/cost,detail)])
            elif idx==34:
                values=[]
                for kind,factor in [('infantry',0),('vehicle',.1),('vehicle',.8),('helicopter',0)]:
                    armor=p['armor']*factor
                    shot=self.damage(a,self.d,target=DpsTarget(kind,None if armor else 0,armor,armor,self.d,self.target.cover_reduction))
                    values.append(shot.effective if shot else None)
                g.rows.append((title,values))
            elif idx==35 and damage and damage.effective>0 and self.health>0:
                g.kind,g.x='interval',L('总伤害','Total damage')
                total=ceil(self.health/damage.effective)*damage.effective
                g.add(title+' · '+L('有效','Useful'),[(0,self.health)])
                g.add(L('溢出','Excess'),[(self.health,total,f'+{total-self.health:g}')])
        return g

