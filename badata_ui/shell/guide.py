from badata.i18n.i18n import tr
from badata_ui.tour import TourOverlay


class MainGuide:
    """shell / guide behavior for MainWindow."""

    def _tour_steps(self):
        """返回引导步骤：每步包含目标控件（可带 prepare 先切页）与标题/说明。"""
        unit = self.unit_explorer
        return [
            {
                "prepare": lambda: (self.show_tabs(), self.tabs.setCurrentWidget(unit)),
                "target": lambda: self.tabs.tabBar(),
                "title": tr("标签页"),
                "text": tr("七个主标签页"),
            },
            {
                "prepare": lambda: self.tabs.setCurrentWidget(unit),
                "target": lambda: unit.search_input,
                "title": tr("搜索"),
                "text": tr("输入名称或 ID 快速定位条目。"),
            },
            {
                "target": lambda: unit.category_combo,
                "title": tr("筛选"),
                "text": tr("按国家 / 类别 / 类型筛选列表。"),
            },
            {
                "target": lambda: unit.sort_combo,
                "title": tr("排序"),
                "text": tr("按名称或 DPS 排序列表。"),
            },
            {
                "target": lambda: unit.compare_btn,
                "title": tr("对比"),
                "text": tr("点此打开对比页，可把条目拖入进行对比。"),
            },
            {
                "target": lambda: unit.item_list,
                "title": tr("列表"),
                "text": tr("点击查看详情；把条目拖出窗口可成为独立页面。"),
            },
            {
                "target": lambda: unit.detail_view,
                "title": tr("详情"),
                "text": tr("这里显示所选条目的详细参数。"),
            },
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
                "target": lambda: self.tabs.tabBar(),
                "title": tr("模拟战斗"),
                "text": tr("模拟战斗标签引导"),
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
        ]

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
