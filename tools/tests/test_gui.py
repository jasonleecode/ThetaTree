import os
import time
from unittest import TestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from feed import Feed
from gui import Window
from market import RANGES, STOCKS
from style import font


class GuiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setFont(font(14))

    def setUp(self):
        self.feed = Feed(demo=True)
        self.w = Window(self.feed)
        self.w.show()
        self.addCleanup(self.w.close)

    def wait_until(self, condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(condition())

    def test_all_48_selections(self):
        w = self.w
        self.feed.start()
        self.wait_until(lambda: len(w.quotes) == 8)
        for index, symbol in enumerate(STOCKS):
            w.resize(*((984, 664) if index % 2 else (1250, 795)))
            QTest.mouseClick(w.listing.rows[symbol], Qt.MouseButton.LeftButton)
            for i, span in enumerate(RANGES):
                with self.subTest(symbol=symbol, span=span.label):
                    QTest.mouseClick(w.periods.button(i), Qt.MouseButton.LeftButton)
                    self.wait_until(lambda: w.chart.bars and w.chart.span == span)
                    self.assertEqual(w.symbol, symbol)
                    self.assertEqual(w.chart.bars[-1].price, w.quotes[symbol].price)
                    self.assertEqual(w.detail.quote.symbol, symbol)
                    self.assertGreater(len(w.chart.bars), 100)
                    self.assertFalse(w.grab().isNull())
        QTest.mouseMove(w.chart, QPoint(175, 112))
        self.wait_until(lambda: w.chart.hover is not None)
        self.assertFalse(w.chart.grab().isNull())
        self.assertIn("模拟行情", w.status.text())
        QTest.mouseClick(w.refresh, Qt.MouseButton.LeftButton)
        self.assertFalse(w.refresh.isEnabled())

    def test_slow_old_history_cannot_replace_new_stock(self):
        w = self.w
        w.listing.rows["TQQQ"].click()
        w.periods.button(1).click()
        self.feed.output.put(("history", ("AAPL", "30min"), [], "wrong stock"))
        self.feed.output.put(("history", ("TQQQ", "1min"), [], "wrong interval"))
        w.consume()
        self.assertEqual(w.key, ("TQQQ", "5min"))
        self.assertFalse(w.history_error)
        self.assertFalse(w.chart.bars)

    def test_no_fake_prices_on_error(self):
        self.feed.demo = False
        self.feed.output.put(("init_error", "网络断开"))
        self.w.consume()
        self.assertIn("网络断开", self.w.chart.message)
        self.assertFalse(self.w.quotes)
        self.assertFalse(self.w.chart.bars)

    def test_delayed_status_clears_after_real_quotes(self):
        from demo import DemoSource
        self.feed.demo = False
        quotes = DemoSource().quotes()
        self.feed.output.put(("quotes", quotes, "未获美股实时行情权限", "US"))
        self.w.consume()
        self.assertIn("延迟约 15 分钟", self.w.status.text())
        self.assertEqual(len(self.w.quotes), 8)
        self.feed.output.put(("quotes", quotes, "", "US"))
        self.w.consume()
        self.assertIn("快照", self.w.status.text())

    def test_add_search_filter_and_remove(self):
        from unittest.mock import patch
        from PyQt6.QtWidgets import QMessageBox
        w = self.w
        w.catalogs["HK"] = {"00700": "腾讯控股", "00001": "长和"}
        w.catalogs["CN"] = {"600519": "贵州茅台"}
        w.listing.buttons["HK"].click()
        self.assertFalse(w.listing.rows)
        self.assertIsNone(w.symbol)
        self.feed.start()
        w.listing.add.click()
        dialog = w.dialog
        dialog.search.setText("腾讯")
        self.assertEqual(dialog.symbol, "00700")
        QTest.keyClick(dialog.search, Qt.Key.Key_Return)
        self.wait_until(lambda: "00700" in w.quotes and w.chart.bars)
        self.assertEqual(w.symbol, "00700")
        self.assertIn("HKD", w.subtitle.text())
        w.listing.add.click()
        w.dialog.search.setText("700")
        self.assertFalse(w.dialog.save.isEnabled())
        w.dialog.reject()
        w.listing.buttons["CN"].click()
        w.listing.add.click()
        w.dialog.search.setText("600519")
        w.dialog.save.click()
        self.wait_until(lambda: "600519" in w.quotes and w.chart.bars)
        self.assertIn("CNY", w.subtitle.text())
        self.assertEqual(list(w.listing.rows), ["600519"])
        w.listing.buttons[""].click()
        self.assertEqual(len(w.listing.rows), 10)
        self.wait_until(lambda: w.listing.scroll.verticalScrollBar().value() > 0)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            w.remove_stock("600519")
        self.assertNotIn("600519", w.store.stocks())
        self.assertNotIn("600519", w.feed.symbols)
        self.assertEqual(w.symbol, "AAPL")

    def test_drag_reorder_click_cancel_and_keep_selection(self):
        w = self.w
        rows = w.listing.rows
        left = Qt.MouseButton.LeftButton

        def drag(symbol, other, cancel=False):
            start, end = rows[symbol], rows[other]
            target = start.mapFromGlobal(end.mapToGlobal(end.rect().center()))
            QTest.mousePress(start, left, pos=start.rect().center())
            QTest.mouseMove(start, target, 15)
            self.assertTrue(w.listing.drag.active)
            if cancel:
                QTest.keyClick(start, Qt.Key.Key_Escape)
            QTest.mouseRelease(start, left, pos=target)
            self.assertFalse(w.listing.drag.active)

        QTest.qWait(30)
        drag("TQQQ", "MSFT")
        self.assertEqual(list(w.listing.rows)[1], "TQQQ")
        self.assertEqual(w.symbol, "AAPL")
        drag("TQQQ", "AMZN", cancel=True)
        self.assertEqual(list(w.store.stocks())[1], "TQQQ")
        drag("TQQQ", "AMZN")
        self.assertEqual(list(w.store.stocks())[5], "TQQQ")
        self.assertEqual(w.symbol, "AAPL")
        QTest.mouseClick(rows["MSFT"], left)
        self.assertEqual(w.symbol, "MSFT")

    def test_menu_pin_alert_and_manage(self):
        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QPushButton
        w = self.w
        row = w.listing.rows["TQQQ"]

        def trigger(index):
            def click():
                menu = self.app.activePopupWidget()
                button = menu.actionGeometry(menu.actions()[index])
                QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=button.center())
            QTimer.singleShot(20, click)
            w.listing.context(row, row.rect().center())

        trigger(0)
        self.assertTrue(row.pinned)
        self.assertEqual(list(w.store.stocks())[0], "TQQQ")
        trigger(0)
        self.assertFalse(row.pinned)
        self.assertEqual(list(w.store.stocks())[-1], "TQQQ")
        trigger(1)
        editor = w.alert_dialog
        self.assertEqual(editor.stock.currentData(), "TQQQ")
        editor.save.click()
        editor.save.click()
        self.assertEqual(len(w.alerts.rules), 1)
        editor.period.setCurrentIndex(3)
        editor.metric.setCurrentIndex(1)
        editor.value.setValue(5)
        editor.save.click()
        self.assertEqual(len(w.alerts.rules), 2)
        self.assertEqual(w.alerts.rules[0].minutes, 60)
        self.assertEqual(w.alerts.rules[0].metric, "price")
        editor.rules.itemWidget(editor.rules.item(0)).findChildren(QPushButton)[0].click()
        self.assertFalse(w.alerts.rules[0].enabled)
        editor.rules.itemWidget(editor.rules.item(0)).findChildren(QPushButton)[1].click()
        self.assertEqual(len(w.alerts.rules), 1)
        editor.close()

    def test_unified_positions_quotes_edit_and_alerts(self):
        from decimal import Decimal
        from unittest.mock import patch
        from PyQt6.QtWidgets import QMessageBox
        from portfolio import DATA, BADGE

        w, p = self.w, self.w.portfolio
        w.listing.rows["TQQQ"].click()
        w.periods.button(4).click()
        self.feed.start()
        w.pages.button(1).click()
        self.wait_until(lambda: p.synced and w.chart.bars)
        self.assertIsNone(p.current().local_id)
        self.assertTrue(w.position_detail.edit.isHidden())
        self.assertEqual(w.span, RANGES[4])
        original = list(p.broker)
        p.add.click()
        dialog = p.dialog
        dialog.save.click()
        self.assertTrue(dialog.error.isVisible())
        dialog.platform.setCurrentText("平台一")
        dialog.symbol.setText("amd")
        dialog.quantity.setText("1.25")
        dialog.cost.setText("120.4")
        dialog.save.click()
        self.wait_until(lambda: w.symbol == "AMD" and w.chart.bars and p.current().price is not None)
        self.assertTrue(w.position_detail.edit.isVisible())
        self.assertEqual(p.current().quantity, Decimal("1.25"))
        self.assertEqual(p.current().key, w.position_detail.row.key)
        self.assertNotIn("AMD", w.store.stocks())
        self.assertEqual(len(p.holdings()), len(original) + 1)
        usd_header, positions = p.groups["USD"]
        self.assertEqual(usd_header.data(DATA)[1], sum(it.data(DATA).value for it, _ in positions))
        self.assertEqual(len([r for r in p.holdings() if r.symbol == "AMD"]), 2)
        self.assertIn("41.25 股", w.position_detail.aggregate)
        key = p.current().key
        p.receive(p.target, original, "")
        self.assertEqual(p.current().key, key)
        self.assertTrue(w.chart.bars)
        self.assertEqual(w.span, RANGES[4])
        w.position_detail.edit.click()
        p.dialog.cost.setText("125.84")
        p.dialog.save.click()
        self.assertEqual(p.current().cost, Decimal("125.84"))
        self.assertEqual(p.broker, original)
        w.delays["US"] = "延迟"
        w.update_plot()
        self.assertEqual(p.list.currentItem().data(BADGE), "延")
        w.alert_button.click()
        self.assertEqual(w.alert_dialog.stock.currentData(), "AMD")
        w.alert_dialog.save.click()
        w.alert_dialog.accept()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            w.position_detail.delete.click()
        self.assertEqual(len(p.records.read()), 1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            w.position_detail.delete.click()
        self.assertEqual(p.records.read(), [])
        self.assertEqual(p.holdings(), original)
        w.pages.button(0).click()
        self.assertEqual(w.symbol, "TQQQ")
        self.assertIsNone(p.sync.target)
        self.assertIn("AMD", w.feed.symbols)
        self.assertNotIn("AMD", w.store.stocks())
        self.assertNotIn("00700", w.feed.symbols)
        w.alerts.remove(w.alerts.rules[0].id)
        w.refresh_alerts()
        self.assertNotIn("AMD", w.feed.symbols)

    def test_manual_mode_is_independent_from_late_and_failed_sync(self):
        from demo import demo_positions
        w, p = self.w, self.w.portfolio
        w.pages.button(1).click()
        self.wait_until(lambda: p.broker)
        live_target = p.target
        p.receive(live_target, None, "同步失败")
        self.assertIn("沿用", p.status.text())
        self.assertTrue(p.broker)
        p.source.setCurrentIndex(p.source.findData("paper"))
        p.receive(live_target, demo_positions(False), "")
        self.wait_until(lambda: p.synced)
        self.assertFalse(p.broker)
        self.assertIsNone(w.symbol)
        self.assertFalse(w.chart.bars)
        p.add.click()
        p.dialog.platform.setCurrentText("测试平台")
        p.dialog.market.setCurrentIndex(p.dialog.market.findData("HK"))
        p.dialog.symbol.setText("388")
        p.dialog.quantity.setText("100")
        p.dialog.cost.setText("210.5")
        p.dialog.save.click()
        self.assertEqual(p.source.currentData(), "manual")
        self.assertIsNone(p.sync.target)
        self.assertEqual(w.symbol, "00388")
        self.assertIsNone(p.current().price)
        self.assertIsNone(p.current().pnl)
        self.assertIn("00388", w.feed.symbols)
        p.source.setCurrentIndex(p.source.findData("platform:测试平台"))
        w.position_detail.edit.click()
        p.dialog.platform.setCurrentText("新平台")
        p.dialog.symbol.setText("9988")
        p.dialog.save.click()
        self.assertEqual(w.symbol, "09988")
        self.assertNotIn("00388", w.feed.symbols)
        self.assertEqual(len(p.records.read()), 1)
        self.assertNotEqual(p.source.findData("platform:新平台"), -1)
        p.source.setCurrentIndex(p.source.findData("all"))
        self.wait_until(lambda: p.broker)
        self.assertEqual(len(p.holdings()), 4)
        self.assertEqual(w.symbol, "09988")
        w.refresh.click()
        self.assertEqual(p.records.read()[0].symbol, "09988")
        self.assertFalse(w.grab().isNull())
