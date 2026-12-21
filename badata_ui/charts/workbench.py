"""Chart selection, background computation and shared workspaces."""
import csv
import json
from collections import OrderedDict
from copy import copy, deepcopy
from PySide6.QtCore import QObject, Qt, QThreadPool, QTimer, Signal, QSettings, QSignalBlocker
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
    QSpinBox, QSplitter, QVBoxLayout, QWidget,
)
from badata.i18n.i18n import get_language
from badata.i18n.i18n import tr
from badata_ui.common.tasks import BackgroundTask, TaskSlot
from badata_ui.item_drop import ITEM_MIME_TYPE
from badata_ui.catalog.readings import name_of
from badata_ui.catalog.unit.profiles import local as L
from .catalog import TABLES, GROUPS, chart_keys, title as chart_title
from .telemetry import Analysis, FIELDS, AMMO_FIELDS, SIM, HIT, KILL
from .telemetry_canvas import Canvas, value

POOL=QThreadPool()
POOL.setMaxThreadCount(2)
NAMES=(('单位','Units'),('武器','Weapons'),('弹药','Ammunition'))
TITLE=('图表工作台','Chart Workspace')
TAB=('性能分析','Performance Analysis')
LAYOUTS=(('单图','Single'),('左右双图','Side by side'),('上下双图','Vertical pair'),
         ('四宫格','Four plots'),('六宫格','Six plots'),('主图与双辅图','Main + two'))
COUNTS=(1,2,2,4,6,3)


def combo():
    c=QComboBox()
    c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    c.setMinimumContentsLength(8)
    c.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
    return c


def button(row,text,slot):
    b=QPushButton(text,autoDefault=False)
    b.clicked.connect(slot)
    row.addWidget(b)
    return b


def row(layout):
    line=QHBoxLayout()
    line.setSpacing(4)
    layout.addLayout(line)
    return line


def defaults(dm):
    return dict(distance=round(dm.dps_target.distance) or 1000,range=3000,seconds=30,
                target=None,face='Front',foes=[],hp=100,armor=500,stock=0,carrier=None,
                trials=20,seed=42,window=3,scope='category',x='cost',y='hp',
                ax='GroundRange',ay='PenetrationAtGroundRange',ammo=None,flight=False,
                optimize='dps',output='dps',mobility='limit',armor_override=False,
                ke=round(dm.dps_target.kinetic or 0),heat=round(dm.dps_target.chemical or 0))


def options(dm,record,ids=None):
    if ids is not None:
        return [dm.id_maps['Options'][key] for key in ids]
    saved=dm.get_unit_option_state(record['Id'])
    return saved if saved is not None else dm.get_default_unit_options(record['Id'])


def picker(records,empty):
    c=combo()
    c.setEditable(True)
    c.setInsertPolicy(QComboBox.NoInsert)
    c.completer().setFilterMode(Qt.MatchContains)
    c.setMinimumWidth(145)
    c.addItem(empty,None)
    for rec in records:
        c.addItem(f"{name_of(rec)}  #{rec['Id']}",rec['Id'])
    return c


class Events(QObject):
    done=Signal(object,str)
    progress=Signal(int,int)


class Compute(BackgroundTask):
    def __init__(self,dm,entries,p,idx):
        super().__init__(Events())
        # Publication replaces the manager's indexes. Hold the generation from submission.
        snapshot=copy(dm)
        snapshot.AMMO_BLACKLIST=set(dm.AMMO_BLACKLIST)
        snapshot._default_option_cache=dict(getattr(dm,'_default_option_cache',{}) or {})
        snapshot.unit_option_states=dict(dm.unit_option_states)
        self.args=snapshot,entries,p
        self.idx=idx

    def run(self):
        try:
            data=Analysis(*self.args,self.cancel,self.events.progress.emit).run(self.idx)
        except InterruptedError:
            return
        except Exception as exc:
            self.events.done.emit(None,tr(str(exc)))
        else:
            if not self.cancel.is_set():
                self.events.done.emit(data,'')


class Settings(QDialog):
    def __init__(self,panel):
        super().__init__(panel)
        self.setWindowTitle(L('图表参数','Chart settings'))
        self.resize(490,570)
        layout=QVBoxLayout(self)
        area=QScrollArea(widgetResizable=True)
        layout.addWidget(area)
        page=QWidget()
        area.setWidget(page)
        form=QFormLayout(page)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.fields={}
        self.p=panel.params.copy()
        dm=panel.dm
        idx=panel.index()
        def put(key,caption,control):
            if isinstance(control,QComboBox):
                control.setCurrentIndex(max(0,control.findData(self.p[key])))
            elif isinstance(control,QCheckBox):
                control.setChecked(self.p[key])
            else:
                control.setValue(self.p[key])
            form.addRow(L(*caption),control)
            self.fields[key]=control
        def choose(key,caption,values):
            c=combo()
            for k,v in values.items():
                c.addItem(L(*v),k)
            put(key,caption,c)
        def spin(key,caption,maximum,suffix='',minimum=1):
            put(key,caption,QSpinBox(minimum=minimum,maximum=maximum,suffix=suffix))
        if idx<=3:
            choose('scope',('参照组','Peers'),{'category':('同类','Category'),'all':('全部','All'),
                                              'nation':('同国同类','Country + category'),'cost':('同类点数 ±20%','Category ±20% cost'),
                                              'specialization':('同类且专精有交集','Category + shared specialization')})
        if idx in (1,36):
            choose('x' if idx==1 else 'ax',('横轴','X axis'),FIELDS if idx==1 else AMMO_FIELDS)
        if idx in (1,3,7,36):
            choose('y' if idx!=36 else 'ay',('指标','Metric'),FIELDS if idx!=36 else AMMO_FIELDS)
        if idx in SIM|{8,15,17,18,19,20,23,25,26,27,29,30,31,32,33,35}:
            units=(u for u in dm.id_maps['Units'].values() if u.get('Type') in (2,4,8) and u.get('CategoryType')!=4)
            first = L('全局目标','Global target') if idx not in SIM else L('选择对手','Opponent')
            if idx==14:
                first=L('已选单位相互对战','Selected units vs each other')
            put('target',('目标（默认配装）','Target (defaults)'),picker(units,first))
            choose('face',('目标朝向','Facing'),{'Front':('正面','Front'),'Sides':('侧面','Side'),'Rear':('后方','Rear')})
        if idx in (8,15,17,18,25,26,33,35):
            put('armor_override',('使用自定义载具防护','Custom vehicle armor'),QCheckBox())
            spin('ke',('抗穿','Kinetic armor'),10000,'',0)
            spin('heat',('抗破','Chemical armor'),10000,'',0)
        if idx in (18,19,20,27,33,35):
            spin('hp',('自定义目标生命值','Custom target HP'),100000)
        if idx==12:
            choose('mobility',('机动指标','Mobility'),{'limit':('速度上限','Speed limits'),
                'speed':('匀加速估算','Constant acceleration'),'travel':('行驶距离估算','Travel estimate')})
        if idx==19:
            choose('output',('显示指标','Output'),{'dps':('持续 DPS','Sustained DPS'),
                'hit':HIT,'shots':KILL,'time':('击杀时间 s','Time to kill s')})
        if idx==20:
            choose('optimize',('选弹依据','Optimize for'),{'dps':('持续 DPS','Sustained DPS'),
                'hit':HIT,'time':('最短击杀时间','Shortest kill time'),'cost':('最低击杀补给','Lowest supply cost')})
        if idx in (19,20,27,34):
            spin('armor',('防护上限','Armor ceiling'),10000)
        if idx in (5,8,18,19,20,26,27,29):
            spin('range',('扫描上限','Max range'),50000,' m')
        if idx in {6,10,14,15,16,17,23,25,30,31,32,33,34,35}:
            spin('distance',('交战距离','Distance'),50000,' m',0)
        if idx in SIM|{12,13,15,16,17,22,25}:
            spin('seconds',('时长','Duration'),600,' s')
        if idx in SIM:
            spin('seed',('随机种子','Seed'),2147483647,'',0)
            if idx!=10:
                spin('trials',('每组场次','Trials per group'),1000)
        if idx==17:
            spin('window',('滑动窗口','Window'),60,' s')
        if idx==18:
            put('flight',('计入飞行时间','Include flight'),QCheckBox())
        if 15<=idx<=25 and panel.entries and idx!=20:
            wid=panel.entries[0][0]['Id']
            ids=dict.fromkeys(r.get('AmmunitionId') for r in dm.get_weapon_ammunitions(wid))
            store=dm.id_maps['Ammunitions']
            put('ammo',('弹药','Ammunition'),picker([store[i] for i in ids if i in store],L('首个适配弹种','First compatible round')))
            if idx in (15,16,17,18,22,25):
                put('carrier',('挂载平台','Platform'),picker(dm.get_weapon_units(wid),L('手动备弹','Manual stock')))
                spin('stock',('手动备弹（0 不限）','Stock (0 unlimited)'),50000,'',0)
        if not self.fields:
            form.addRow(QLabel(L('此图直接使用已选条目的数据。','This chart uses the selected records directly.')))
        self.store=QSettings('BAData','Telemetry')
        preset='settings/'+str(idx)+'/'+dm.data_source_status().splitlines()[0]
        controls=row(layout)
        def read():
            return {k:(c.currentData() if isinstance(c,QComboBox) else c.isChecked() if isinstance(c,QCheckBox)
                       else c.value()) for k,c in self.fields.items()}
        def save():
            self.store.setValue(preset,json.dumps(read()))
        def load():
            try:
                values=json.loads(self.store.value(preset,'{}'))
            except (ValueError,TypeError):
                return
            for key,c in self.fields.items():
                if key not in values:
                    continue
                v=values[key]
                if isinstance(c,QComboBox):
                    c.setCurrentIndex(max(0,c.findData(v)))
                elif isinstance(c,QCheckBox):
                    c.setChecked(bool(v))
                elif type(v) is int:
                    c.setValue(v)
        button(controls,L('保存预设','Save preset'),save)
        button(controls,L('载入预设','Load preset'),load)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        controls.addWidget(buttons)
        self.read=read


class Panel(QFrame):
    def __init__(self,dm,table='Units',entries=(),idx=None,parent=None,*,fixed=False):
        super().__init__(parent)
        self.dm=dm
        self.params=defaults(dm)
        self.entries=list(entries)
        self.table=table
        self.tasks=TaskSlot(self)
        self.cache=OrderedDict()
        self.pending=True
        self.windows=[]
        self.comparison=None
        self.chart_settings={}
        self.setAcceptDrops(True)
        self.setMinimumWidth(350)
        self.setMinimumHeight(390)
        self.setProperty('orbit','strip')
        layout=QVBoxLayout(self)
        layout.setContentsMargins(8,7,8,7)
        layout.setSpacing(5)
        top=row(layout)
        self.types=combo()
        top.addWidget(self.types,1)
        self.chart=combo()
        top.addWidget(self.chart,3)
        # The comparison tab already identifies the chart and its data category.
        self.fixed=fixed
        if fixed:
            self.types.hide()
            self.chart.hide()
        self.setup=button(top,'',self.configure)
        self.more=button(top,'⋯',self.menu)
        self.controls=row(layout)
        self.objects=combo()
        self.controls.addWidget(self.objects,1)
        self.plus=button(self.controls,'＋',self.add_item)
        self.minus=button(self.controls,'−',self.remove_item)
        self.go=button(self.controls,'',self.execute)
        self.go.setProperty('orbit','primary')
        self.canvas=Canvas()
        self.canvas.selected.connect(self.select_record)
        layout.addWidget(self.canvas,1)
        self.plot_layout=layout
        self.readout=QLabel()
        self.readout.setProperty('orbit','mono')
        self.readout.setTextFormat(Qt.PlainText)
        self.readout.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.readout.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.canvas.reading.connect(self.show_reading)
        layout.addWidget(self.readout)
        self.note=QLabel()
        self.note.setWordWrap(True)
        self.note.setProperty('orbit','meta')
        self.note.setTextFormat(Qt.PlainText)
        layout.addWidget(self.note)
        self.translate(idx)
        self.types.currentIndexChanged.connect(self.change_type)
        self.chart.currentIndexChanged.connect(self.invalidate)
        self.objects.activated.connect(self.promote)

    def index(self):
        return self.chart.currentData()

    def translate(self,idx=None):
        idx=idx or self.index() or GROUPS[TABLES.index(self.table)][0]
        self.lang=get_language()
        with QSignalBlocker(self.types):
            self.types.clear()
            for i,key in enumerate(TABLES):
                self.types.addItem(L(*NAMES[i]),key)
            self.types.setCurrentIndex(TABLES.index(self.table))
        self.setup.setText(L('参数','Setup'))
        self.more.setToolTip(L('图例、导出与独立窗口','Legend, export and window'))
        self.plus.setToolTip(L('添加条目','Add record'))
        self.minus.setToolTip(L('移除首项','Remove primary'))
        self.objects.setToolTip(L('选择条目将其设为首项。单对象图使用首项。','Select the primary record used in single-record plots.'))
        self.canvas.setToolTip(L('单击锁定 · Shift 单击设基准 · 拖动缩放 · 右键重置 · 双击图例独显',
                                 'Click to pin · Shift-click for baseline · Drag to zoom · Right-click to reset · Double-click legend to isolate'))
        self.update_types(idx)

    def update_types(self,idx):
        with QSignalBlocker(self.chart):
            self.chart.clear()
            for i in chart_keys(self.table):
                self.chart.addItem(chart_title(self.table,i),i)
            self.chart.setCurrentIndex(max(0,self.chart.findData(idx)))
        self.update_objects()

    def update_objects(self):
        self.objects.clear()
        for j,(v,opts) in enumerate(self.entries,1):
            self.objects.addItem(f"{j:02} / {name_of(v)}  #{v['Id']}")
            self.objects.setItemData(j-1,' / '.join(name_of(o) for o in opts or []),Qt.ToolTipRole)
        self.objects.setPlaceholderText(L('拖入条目或点 ＋','Drop a record or use +'))
        self.minus.setEnabled(bool(self.entries))
        self.invalidate()

    def change_type(self):
        self.table=self.types.currentData()
        self.params=defaults(self.dm)
        self.entries.clear()
        self.update_types(None)

    def promote(self,index):
        if index>0:
            self.entries.insert(0,self.entries.pop(index))
            self.params.update(ammo=None,carrier=None)
            self.update_objects()

    def remove_item(self):
        if self.entries:
            self.entries.pop(0)
            self.params.update(ammo=None,carrier=None)
            self.update_objects()

    def select_record(self,uid,ids=None):
        v=self.dm.id_maps[self.table].get(uid)
        if not v:
            return
        opts=options(self.dm,v,ids) if self.table=='Units' else []
        if (v,opts) not in self.entries:
            self.entries.append((v,opts))
        index=self.entries.index((v,opts))
        if index:
            self.promote(index)
        else:
            self.update_objects()

    def add_item(self):
        dialog=QDialog(self)
        dialog.setWindowTitle(L('添加条目','Add record'))
        layout=QVBoxLayout(dialog)
        c=picker(self.dm.id_maps[self.table].values(),L('按名称或 ID 搜索','Search by name or ID'))
        c.setMinimumWidth(360)
        layout.addWidget(c)
        ok=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        ok.accepted.connect(dialog.accept)
        ok.rejected.connect(dialog.reject)
        layout.addWidget(ok)
        if dialog.exec() and c.currentData() is not None and c.currentText()==c.itemText(c.currentIndex()):
            self.select_record(c.currentData())
        dialog.deleteLater()

    def dragEnterEvent(self,e):
        if e.mimeData().hasFormat(ITEM_MIME_TYPE):
            e.acceptProposedAction()

    def dropEvent(self,e):
        try:
            data=json.loads(bytes(e.mimeData().data(ITEM_MIME_TYPE)))
            table,uid=data['data_key'],data['id']
            ids=data.get('options')
            if table not in TABLES or type(uid) is not int or uid not in self.dm.id_maps[table]:
                return
            if ids is not None and (not isinstance(ids,list) or any(type(i) is not int or i not in self.dm.id_maps['Options'] for i in ids)):
                return
        except (KeyError,ValueError,TypeError,RecursionError):
            return
        if table=='Units' and (self.table!='Units' or e.modifiers() & Qt.ShiftModifier):
            self.params['target']=uid
            self.params['armor_override']=False
            self.invalidate()
        elif table=='Ammunitions' and self.table=='Weapons' and self.entries:
            wid=self.entries[0][0]['Id']
            if not any(link.get('AmmunitionId')==uid for link in self.dm.get_weapon_ammunitions(wid)):
                return
            self.params['ammo']=uid
            self.invalidate()
        else:
            if table!=self.table:
                if self.fixed:
                    return
                self.types.setCurrentIndex(TABLES.index(table))
            self.select_record(uid,ids)
        e.acceptProposedAction()

    def configure(self):
        if isinstance(self.index(),str):
            return
        d=Settings(self)
        if d.exec():
            self.params.update(d.read())
            self.invalidate()
        d.deleteLater()

    def show_reading(self,text):
        self.readout.setText(text)
        self.readout.setToolTip(text)

    def comparison_settings(self):
        view=self.comparison
        if view is not None and view.chart_widget is not None:
            self.chart_settings[view.data_key+'/'+view.chart_type]=view.settings()
        return self.chart_settings.copy()

    def show_comparison(self):
        from .comparison_view import ComparisonView
        self.pending=False
        key=self.index()
        saved=self.chart_settings.get(self.table+'/'+key,{})
        self.comparison=ComparisonView(self.dm,self.table,self.entries,key,saved)
        self.plot_layout.insertWidget(self.plot_layout.indexOf(self.canvas),self.comparison,1)
        self.canvas.hide()
        self.comparison.show()
        self.readout.hide()
        self.note.hide()

    def invalidate(self):
        self.tasks.cancel()
        self.comparison_settings()
        if self.comparison is not None:
            self.plot_layout.removeWidget(self.comparison)
            self.comparison.hide()
            self.comparison.deleteLater()
            self.comparison=None
        self.setup.setVisible(not isinstance(self.index(),str))
        self.canvas.show()
        self.readout.show()
        self.note.show()
        self.chart.setToolTip(self.chart.currentText())
        self.pending=True
        self.canvas.placeholder=(L('拖入条目或点 ＋ 添加','Drop a record or use +') if not self.entries
                                 else L('选择对手后开始模拟','Choose an opponent and run') if self.index() in SIM
                                 else L('准备图表…','Preparing chart…'))
        self.canvas.set_plot(None)
        self.go.setText(L('开始模拟','Simulate') if self.index() in SIM else L('刷新','Refresh'))
        self.show_reading(L('拖入条目或点 ＋ 添加','Drop a record or use +') if not self.entries else self.chart.currentText())
        self.note.setText(L('在参数中设置目标、时长和试验次数。','Set opponent, duration and trials in Setup.') if self.index() in SIM else '')
        if self.isVisible() and self.index() not in SIM and self.entries:
            QTimer.singleShot(0,self,self.auto)

    def auto(self):
        if self.pending and self.isVisible() and self.index() not in SIM and self.entries:
            self.execute()

    def showEvent(self,event):
        super().showEvent(event)
        if self.lang!=get_language():
            self.translate()
        self.auto()

    def changeEvent(self,event):
        super().changeEvent(event)
        if hasattr(self,'canvas'):
            self.canvas.update()

    def hideEvent(self,event):
        if self.tasks.current:
            self.invalidate()
        super().hideEvent(event)

    def execute(self):
        if self.tasks.current:
            self.invalidate()
            self.pending=False
            self.canvas.placeholder=L('已取消','Cancelled')
            self.show_reading(L('已取消','Cancelled'))
            return
        if not self.entries:
            self.add_item()
            return
        idx=self.index()
        if isinstance(idx,str):
            if self.comparison is not None:
                self.invalidate()
            self.show_comparison()
            return
        self.pending=False
        self.token=(idx,self.lang,repr(self.params),repr(self.dm.dps_target),frozenset(self.dm.AMMO_BLACKLIST),
                    tuple((u['Id'],tuple(o['Id'] for o in opts or [])) for u,opts in self.entries))
        if self.token in self.cache:
            self.display(self.cache[self.token])
            return
        self.show_reading(L('计算中…','Computing…'))
        self.canvas.placeholder=L('计算中…','Computing…')
        self.canvas.set_plot(None)
        self.go.setText(L('取消','Cancel'))
        job=Compute(self.dm,list(self.entries),self.params.copy(),idx)
        self.tasks.submit(job,POOL,[(job.events.done,self.done),(job.events.progress,self.progress)])

    def progress(self,n,total):
        if self.tasks.accepts(self.sender()):
            self.show_reading(f'SIM / {n:,}  ·  {total:,}')

    def done(self,g,error):
        if self.tasks.finish(self.sender()) is None:
            return
        if g:
            self.cache[self.token]=g
            if len(self.cache)>6:
                self.cache.popitem(last=False)
        self.display(g,error)

    def display(self,g,error=''):
        self.go.setText(L('开始模拟','Simulate') if self.index() in SIM else L('刷新','Refresh'))
        self.canvas.set_plot(g)
        if not g:
            self.canvas.placeholder=L('无法绘图，请检查参数','Check chart settings')
            self.show_reading(L('无法绘图','Unable to plot'))
            self.note.setText(error)
            return
        p=self.params
        info=[]
        target=self.dm.id_maps['Units'].get(p['target'])
        if target and self.index() not in (1,2,3,4,7,9,11,12,13,16,21,22,24,28,34,36):
            info.append(name_of(target))
        if self.index() in (6,10,14,15,16,17,23,25,30,31,32,33,34,35):
            info.append(f'{p["distance"]:,} m')
        if self.index() in (18,27,35) and not target:
            info.append(f'{p["hp"]:,} HP')
        if self.index() in (8,15,17,18,25,26,33,35):
            if p['armor_override']:
                info.append(f"KE {p['ke']} / HEAT {p['heat']}")
            elif not target:
                info.insert(0,L('全局目标','Global target')+' / '+{
                    'infantry':L('步兵','Infantry'),'vehicle':L('载具','Vehicle'),
                    'helicopter':L('直升机','Helicopter')}.get(self.dm.dps_target.kind,self.dm.dps_target.kind))
        if not g.series and not g.rows and not g.note:
            info.append(L('检查目标类型、射程与配弹记录。','Check target type, range and ammunition.'))
        self.note.setText(' · '.join(info+[g.note] if g.note else info))
        self.show_reading(self.chart.currentText()+'   /   '+g.source)


    def menu(self):
        m=QMenu(self)
        m.addAction(L('独立窗口','Open window'),self.detach)
        if self.comparison is not None and self.comparison.chart_widget is not None:
            m.addAction(L('导出 PNG','Export PNG'),self.export_comparison)
        host=self.window()
        if self.entries and hasattr(host,'navigate_to'):
            m.addAction(L('打开首项资料卡','Open primary dossier'),
                        lambda:host.navigate_to(self.table,self.entries[0][0]['Id']))
        if self.canvas.plot:
            m.addAction(L('复制读数','Copy reading'),lambda: QApplication.clipboard().setText(self.readout.text()))
            m.addAction(L('重置视图','Reset view'),lambda: self.canvas.set_plot(self.canvas.plot))
            if len(self.canvas.plot.series)>1:
                legend=m.addMenu(L('显示序列','Visible series'))
                for i,(title,_) in enumerate(self.canvas.plot.series):
                    a=legend.addAction(title)
                    a.setCheckable(True)
                    a.setChecked(i not in self.canvas.hidden)
                    a.triggered.connect(lambda _,j=i:self.toggle_series(j))
                if self.canvas.plot.kind in ('line','step','bars'):
                    for percent,title in enumerate((L('相对基准的差值','Difference from baseline'),
                                                    L('相对基准的百分比','Percent change'))):
                        sub=m.addMenu(title)
                        for i,(name,_) in enumerate(self.cache[self.token].series):
                            sub.addAction(name,lambda checked=False,j=i,p=percent:self.difference(j,p))
                    m.addAction(L('恢复原值','Show original values'),lambda:self.display(self.cache[self.token]))
            for fmt in ('PNG','SVG','CSV'):
                m.addAction(L('导出 ','Export ')+fmt,lambda checked=False,f=fmt:self.export(f))
        m.exec(self.more.mapToGlobal(self.more.rect().bottomLeft()))
        m.deleteLater()

    def toggle_series(self,i):
        self.canvas.hidden.symmetric_difference_update({i})
        self.canvas.update()

    def difference(self,i,percent=False):
        g=deepcopy(self.cache[self.token])
        title,base=g.series[i]
        values={pt[0]:pt[1] for pt in base}
        g.y='Δ %' if percent else 'Δ '+g.y
        g.note=L('基准','Baseline')+' · '+title+' · '+L('仅比较相同采样点','Matching samples only')
        series=g.series
        g.series=[]
        def delta(x,y):
            ref=values.get(x)
            if ref is None or y is None or (percent and not ref):
                return None
            return (y-ref)*100/abs(ref) if percent else y-ref
        for name,points in series:
            g.add(name,[(x,delta(x,y)) for x,y,*_ in points])
        self.display(g)

    def detach(self):
        win=QDialog(self)
        win.setAttribute(Qt.WA_DeleteOnClose)
        win.setWindowTitle(self.chart.currentText())
        win.resize(950,640)
        clone=Panel(self.dm,self.table,self.entries,self.index())
        clone.params=self.params.copy()
        clone.chart_settings=self.comparison_settings()
        QVBoxLayout(win).addWidget(clone)
        if self.canvas.plot:
            clone.pending=False
            clone.token=self.token
            clone.cache[self.token]=self.cache[self.token]
            clone.display(self.canvas.plot)
        self.windows.append(win)
        win.destroyed.connect(lambda: self.windows.remove(win) if win in self.windows else None)
        win.show()

    def export_comparison(self):
        name,_=QFileDialog.getSaveFileName(self,L('导出图表','Export chart'),
                                           'BAData-'+self.index()+'.png','PNG (*.png)')
        if name and not self.comparison.widget().grab().save(name,'PNG'):
            QMessageBox.warning(self,L('无法导出图表','Export failed'),name)

    def export(self,fmt):
        ext='.'+fmt.lower()
        name,_=QFileDialog.getSaveFileName(self,L('导出图表','Export plot'),f'BAData-{self.index():02}'+ext,f'{fmt} (*{ext})')
        if not name:
            return
        g=self.canvas.plot
        try:
            if fmt=='CSV':
                with open(name,'w',encoding='utf-8-sig',newline='') as stream:
                    out=csv.writer(stream)
                    def safe(v):
                        return "'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v
                    out.writerow([self.chart.currentText(),g.source,safe(self.note.text())])
                    if g.rows:
                        out.writerow([g.y,*map(safe,g.columns)])
                        for title,vals in g.rows:
                            out.writerow([safe(title),*vals])
                        for k,v in g.labels.items():
                            out.writerow([k,safe(v)])
                    else:
                        out.writerow(['Series',g.x or 'X',g.y or 'Y','Detail','ID','Size'])
                        for title,pts in g.series:
                            for pt in pts:
                                out.writerow([safe(title),*map(safe,pt)])
            elif fmt=='PNG':
                if not self.canvas.grab().save(name,'PNG'):
                    raise OSError(name)
            else:
                from PySide6.QtSvg import QSvgGenerator
                gen=QSvgGenerator()
                gen.setFileName(name)
                gen.setSize(self.canvas.size())
                gen.setViewBox(self.canvas.rect())
                gen.setTitle(self.chart.currentText())
                painter=QPainter(gen)
                if not painter.isActive():
                    raise OSError(name)
                try:
                    self.canvas.draw(painter)
                finally:
                    painter.end()
        except (ImportError,OSError,ValueError) as exc:
            QMessageBox.warning(self,L('无法导出图表','Export failed'),str(exc))


class Workspace(QWidget):
    def __init__(self,dm):
        super().__init__()
        self.dm=dm
        self.settings=QSettings('BAData','Telemetry')
        self.root=QVBoxLayout(self)
        bar=row(self.root)
        self.mode=combo()
        bar.addWidget(self.mode,1)
        self.link=QCheckBox(checked=True)
        bar.addWidget(self.link)
        self.save=button(bar,'',self.save_layout)
        self.restore=button(bar,'',self.restore_layout)
        self.board=None
        self.panels=[]
        self.retranslate_ui()
        self.mode.currentIndexChanged.connect(self.arrange)
        self.arrange(0)

    def retranslate_ui(self):
        self.setWindowTitle(L(*TITLE))
        self.link.setText(L('同步游标','Sync cursors'))
        self.save.setText(L('保存布局','Save layout'))
        self.restore.setText(L('载入布局','Load layout'))
        mode=max(0,self.mode.currentIndex())
        with QSignalBlocker(self.mode):
            self.mode.clear()
            for pair in LAYOUTS:
                self.mode.addItem(L(*pair))
            self.mode.setCurrentIndex(mode)
        for panel in self.panels:
            panel.translate()

    def arrange(self,mode):
        count=COUNTS[mode]
        while len(self.panels)<count:
            primary=self.panels[0] if self.panels else None
            table=primary.table if primary else 'Units'
            group=GROUPS[TABLES.index(table)]
            panel=Panel(self.dm,table,primary.entries if primary else (),group[len(self.panels)%len(group)],self)
            if primary:
                panel.params=primary.params.copy()
            panel.canvas.cursor.connect(self.relay)
            self.panels.append(panel)
        for panel in self.panels:
            panel.hide()
            panel.setParent(self)
        if self.board:
            self.root.removeWidget(self.board)
            self.board.deleteLater()
        self.board=QSplitter(Qt.Horizontal if mode in (1,5) else Qt.Vertical)
        self.board.setChildrenCollapsible(False)
        self.root.addWidget(self.board,1)
        groups={0:[[0]],1:[[0],[1]],2:[[0],[1]],3:[[0,1],[2,3]],4:[[0,1,2],[3,4,5]],5:[[0],[1,2]]}[mode]
        for indices in groups:
            parent=self.board
            if len(indices)>1:
                parent=QSplitter(Qt.Vertical if mode==5 else Qt.Horizontal)
                parent.setChildrenCollapsible(False)
                self.board.addWidget(parent)
            for i in indices:
                parent.addWidget(self.panels[i])
                self.panels[i].show()
        if mode==5:
            self.board.setSizes([720,440])

    def relay(self,domain,x):
        if not self.link.isChecked():
            return
        for panel in self.panels:
            c=panel.canvas
            if c is self.sender() or c.lock or not c.isVisible() or not c.plot or c.plot.domain!=domain:
                continue
            c.focus=x
            vals=[]
            for title,pts in c.plot.series:
                if pts:
                    pt=min(pts,key=lambda pt:abs(pt[0]-x))
                    vals.append(f'{title} {value(pt[1])}')
            panel.show_reading(f'{value(x)}  ·  '+' / '.join(vals))
            c.update()

    def save_layout(self):
        records=[]
        for panel in self.panels[:COUNTS[self.mode.currentIndex()]]:
            records.append(dict(table=panel.table,chart=panel.index(),params=panel.params,
                                chart_settings=panel.comparison_settings(),
                                entries=[[v['Id'],[o['Id'] for o in opts or []]] for v,opts in panel.entries]))
        self.settings.setValue('workspace',json.dumps(dict(mode=self.mode.currentIndex(),link=self.link.isChecked(),
            panels=records,source=self.dm.data_source_status().splitlines()[0],
            sizes=[s.sizes() for s in [self.board,*self.board.findChildren(QSplitter)]])))
        self.save.setText(L('已保存','Saved'))
        QTimer.singleShot(1500,self,lambda:self.save.setText(L('保存布局','Save layout')))

    def restore_layout(self):
        try:
            cfg=json.loads(self.settings.value('workspace','{}'))
            mode=cfg['mode']
            if cfg['source']!=self.dm.data_source_status().splitlines()[0] or not 0<=mode<len(COUNTS):
                raise ValueError
            restored=[]
            for data in cfg['panels']:
                table=data['table']
                if data['chart'] not in chart_keys(table):
                    raise ValueError
                entries=[]
                for uid,ids in data['entries']:
                    v=self.dm.id_maps[table][uid]
                    entries.append((v,options(self.dm,v,ids) if table=='Units' else []))
                restored.append((data,entries))
            if len(restored)!=COUNTS[mode]:
                raise ValueError
            self.mode.setCurrentIndex(mode)
            self.link.setChecked(cfg['link'])
            for panel,(data,entries) in zip(self.panels,restored):
                panel.table=data['table']
                panel.params=defaults(self.dm)|data['params']
                panel.entries=entries
                panel.translate(data['chart'])
                panel.chart_settings=data.get('chart_settings',{})
            for splitter,sizes in zip([self.board,*self.board.findChildren(QSplitter)],cfg['sizes']):
                splitter.setSizes(sizes)
        except (ValueError,TypeError,KeyError,IndexError):
            QMessageBox.information(self,self.windowTitle(),L('没有与当前数据源匹配的布局。','No matching layout for the active data source.'))

    def dispose_document(self):
        for panel in self.panels:
            panel.tasks.dispose()
            for win in list(panel.windows):
                win.close()

    def closeEvent(self,event):
        self.dispose_document()
        super().closeEvent(event)


def dossier(view,table,record):
    def entries():
        return [(record,list(view.current_selected_options) if table=='Units' else [])]
    idx={'Units':2,'Weapons':15,'Ammunitions':26}[table]
    if table=='Ammunitions':
        if record.get('GenerateSmoke') or (record.get('HealthAOERadius') or 0)>0:
            idx=28
        elif not record.get('PenetrationAtGroundRange'):
            idx=34
    container=QWidget()
    layout=QVBoxLayout(container)
    layout.setContentsMargins(0,0,0,0)
    tabs=view.dossier_tabs
    index=tabs.addTab(container,L(*TAB))
    last_context=None
    def activate(current):
        nonlocal last_context
        if current!=index:
            return
        context={}
        if table=='Weapons':
            context=dict(ammo=view.weapon_panel.ammo.currentData(),
                         carrier=view.weapon_panel.carrier.currentData())
        elif table=='Ammunitions' and getattr(view,'impact_panel',None) is not None:
            impact=view.impact_panel
            if impact.unit.currentData() is not None:
                context=dict(target=impact.unit.currentData(),face=impact.side.currentData(),
                             distance=round(impact.distance.value()))
        if not layout.count():
            panel=Panel(view.dm,table,entries(),idx)
            panel.params.update(context)
            layout.addWidget(panel)
        elif context and context!=last_context:
            panel=layout.itemAt(0).widget()
            if panel.table==table and panel.entries and panel.entries[0][0]['Id']==record['Id']:
                panel.params.update(context)
                panel.invalidate()
        last_context=context
    tabs.currentChanged.connect(activate)
    activate(tabs.currentIndex())
    if table=='Units':
        def refresh():
            if layout.count():
                panel=layout.itemAt(0).widget()
                if panel.table==table:
                    panel.entries=entries()
                    panel.update_objects()
        view.refresh_analysis=refresh

