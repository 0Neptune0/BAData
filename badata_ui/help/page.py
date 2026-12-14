from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QGroupBox, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)
from badata.i18n.i18n import tr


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
        top_row.addWidget(back_btn)
        self.heading = QLabel(tr("使用帮助"))
        self.heading.setStyleSheet("font-size: 20px; font-weight: bold;")
        top_row.addWidget(self.heading)
        top_row.addStretch()
        root.addLayout(top_row)

        intro = QLabel(tr("从下方选择分步引导，或查阅各功能的用法。可随时按 F1 或点击右上角的“?”返回帮助。"))
        intro.setWordWrap(True)
        root.addWidget(intro)

        tour_row = QHBoxLayout()
        tour_btn = QPushButton(tr("开始分步引导"))
        tour_btn.clicked.connect(self.tour_requested.emit)
        tour_row.addWidget(tour_btn)
        battle_tour_btn = QPushButton(tr("战斗使用引导"))
        battle_tour_btn.clicked.connect(self.battle_tour_requested.emit)
        tour_row.addWidget(battle_tour_btn)
        tour_row.addStretch()
        root.addLayout(tour_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        for heading, lines in self._sections():
            group = QGroupBox(heading)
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

    @staticmethod
    def _sections():
        """返回 (标题, [要点...]) 列表，全部使用 tr 以便中英切换。"""
        return [
            (tr("模拟战斗"), [
                tr("① 拖出「模拟战斗」标签页，即可与单位列表并排查看。"),
                tr("② 配置场景：检查改装、受击方向、掩体、高程和水平交战距离；步兵可选择进驻建筑。"),
                tr("③ 运行与复现：点击“开始战斗”；要复现本场，保持其他条件不变，取消“每场随机”，使用摘要中显示的种子。"),
                tr("④ 阅读结果：摘要显示结局、生命和弹药，时间线列出发射、命中、近炸、拦截、减员和士气等事件。这是静止地面交战估算，不是游戏录像回放。"),
            ]),
            (tr("DPS 目标"), [
                tr("在顶栏设置目标类型、装甲、估算距离和掩体；该设置影响 DPS 估算，不替代模拟战斗中双方各自的配置。"),
            ]),
            (tr("程序概览"), [
                tr("本程序用于浏览、检索并对比单位、武器与弹药数据。"),
                tr("七个主标签页"),
                tr("左侧是检索列表，右侧显示所选条目的详情。"),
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
                tr("“弹药性能随距离变化”图表的“纵轴显示”可切换“伤害倍率 (%)”或“伤害数值”。"),
                tr("可调整抗穿 / 抗破装甲，并用鼠标悬停查看各距离的数值。"),
            ]),
            (tr("对比功能"), [
                tr("点击“打开对比页”按钮即可打开对比窗口（即使只选了一个或未选择条目）。"),
                tr("把左侧列表里的单位 / 武器 / 弹药拖到对比页顶部的投放区即可加入对比。"),
                tr("点击对比项胶囊上的 ✕ 可从对比中移除。"),
                tr("在列菜单中切换配置、添加副本或设为基准。"),
                tr("单位对比页的条件状态可选择雷达开启、直升机低空和森林中；条件视野归入传感器参数，条件速度与加速度归入机动参数。"),
                tr("转弯半径比较图包含转弯半径曲线、转弯时间曲线和转弯半径圆弧三个标签页；每页的速度滑条保持同步。"),
                tr("非步兵单位对比可添加单位抗性图表，选择或搜索弹药，也可将弹药拖入选择区域，并按攻击距离和位置计算所需弹药数量。"),
                tr("先打开“性能图表”，再点“＋ 添加标签页”。收起图表或切换布局不会关闭已有图表。"),
            ]),
            (tr("拖出独立页面"), [
                tr("把列表条目拖出所有窗口外松手，会打开一个独立详情窗口。"),
                tr("独立窗口顶部的把手可再拖到对比页加入对比，悬浮的图表也会随对比项一起刷新。"),
            ]),
            (tr("外观与背景"), [
                tr("设置中可切换中文 / English 与深色 / 浅色外观。"),
                tr("可加载背景图片，并用“背景尺寸与位置”的适应方式与滑条自由调整大小与位置；卡片会半透明以透出背景。"),
            ]),
            (tr("弹药黑名单"), [
                tr("可将某弹药加入黑名单，使其不参与 DPS 计算。"),
            ]),
        ]
