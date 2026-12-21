from badata.i18n.i18n import get_language, tr
from badata_ui.tour import TourOverlay


class MainGuide:
    """shell / guide behavior for MainWindow."""

    def _tour_steps(self):
        """返回引导步骤：每步包含目标控件（可带 prepare 先切页）与标题/说明。"""
        unit = self.unit_explorer
        en = get_language() == 'en'
        steps = [{
            'prepare': self.open_home,
            'target': lambda: self.navigation,
            'title': 'Workspace navigation' if en else '主导航',
            'text': ('Click a section heading to collapse or expand it. Click BA DATA to return home.'
                     if en else '点击资料、推演、复盘的分组标题可收起或展开入口。点击左上角 BA DATA 返回首页。'),
        }, {
            'prepare': self.open_home,
            'target': lambda: self.search_button,
            'title': 'Global search' if en else '全局搜索',
            'text': ('Press Ctrl+K to find units, weapons, ammunition and decks.'
                     if en else '按 Ctrl+K 查找单位、武器、弹药和卡组，也可收藏与固定常用记录。'),
        }]

        def show_list():
            self.navigation.reveal('units')
            self._show_explorer(unit)

        if self.tabs.indexOf(unit) >= 0:
            for name, target, description in (
                ("搜索", unit.search_input, "输入名称或 ID 快速定位条目。"),
                ("筛选", unit.category_combo, "按国家 / 类别 / 类型筛选列表。"),
                ("排序", unit.sort_combo, "按名称或 DPS 排序列表。"),
                ("对比", unit.compare_btn, "Open comparisons on the right and drag records into the panel."
                 if en else "在右侧打开对比区，拖入同类条目进行对比。"),
            ):
                steps.append(dict(prepare=show_list, target=lambda widget=target: widget,
                                  title=tr(name), text=tr(description)))
            steps.append({
                'prepare': show_list,
                'target': lambda: unit.item_list,
                'title': 'Unit catalog' if en else '单位',
                'text': ('Units, weapons and ammunition open in tabs at the top. Press Ctrl+F to search beside a dossier. The full catalog keeps its filters and scroll position.'
                         if en else '单位、武器、弹药都能打开资料卡标签。按 Ctrl+F 在资料卡左侧搜索，返回全宽列表会保留原来的筛选和滚动位置。'),
            })
            steps.append({
                'prepare': show_list,
                'target': lambda: self.document_bar,
                'title': 'Open tasks' if en else '已打开的任务',
                'text': ('Click a group to fold it. Drag a tab within its group to reorder or drag it out to detach. Close the separate window to dock it again.'
                         if en else '点击组名折叠或展开。组内拖动标签可排序，拖出标签栏可在独立窗口打开。关闭独立窗口会将标签移回原位。'),
            })
        steps.extend([
            {
                "target": lambda: self.mod_selector,
                "title": tr("数据源"),
                "text": tr("在这里切换原版或已发现的 Mod；浏览与计算使用当前数据源。"),
            },
            {
                "target": lambda: self.dps_target_button,
                "title": tr("DPS 目标"),
                "text": tr("在顶栏设置目标类型、装甲、估算距离和掩体；该设置影响 DPS 估算，不替代模拟战斗中双方各自的配置。"),
            },
            {
                "prepare": lambda: self.navigation.reveal('battle'),
                "target": lambda: self.navigation.buttons['battle'],
                "title": tr("模拟战斗"),
                "text": ('Open the battle simulator or start its walkthrough from Help.'
                         if en else '打开「战斗模拟」设置交战双方。需要帮助时可启动操作引导。'),
            },
            {
                "target": lambda: self.help_button,
                "title": tr("帮助"),
                "text": tr("点此重新查看功能导览与帮助。"),
            },
            {
                "target": lambda: self.settings_button,
                "title": tr("设置"),
                "text": tr("切换语言、外观与背景图片。"),
            },
        ])
        return steps

    def start_tour(self):
        """开始分步高亮引导。"""
        if not self.isVisible() or getattr(self, "_tour_overlay", None) is not None:
            return
        overlay = TourOverlay(self.centralWidget() or self, self._tour_steps())
        overlay.finished.connect(self._on_tour_finished)
        self._tour_overlay = overlay
        overlay.start()

    def _on_tour_finished(self):
        overlay = getattr(self, "_tour_overlay", None)
        self._tour_overlay = None
        if overlay is not None:
            try:
                overlay.deleteLater()
            except RuntimeError:
                pass
