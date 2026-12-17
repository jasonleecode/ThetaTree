"""Desktop watchlist. All widget access stays on the Qt GUI thread."""
from datetime import datetime
import sqlite3
import shutil

from PyQt6.QtCore import QProcess, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget,
)

from chart import Chart
from alerts import Alerts
from alert_dialog import AlertDialog
from feed import Feed
from market import MARKETS, RANGES, market_of, merge_quote, series
from session import SessionGuard, login, restore_geometry, save_geometry
from portfolio import Portfolio, PositionDetail
from watchlist import WatchlistDB, normalize
from stock_dialog import StockDialog
from style import BLUE, BORDER, INK, MUTED, font, glyph
from widgets import Detail, PlotSummary, Watchlist, label, panel


class Window(QWidget):
    def __init__(self, feed, store=None, settings=None):
        super().__init__()
        self.feed = feed
        self.store = store or WatchlistDB(":memory:")
        self.settings = settings
        self.session = SessionGuard(self)
        self.stocks = self.store.stocks()
        self.in_portfolio = False
        self.alerts = Alerts(self.store.db, self.feed.request_minutes, self.notify_alert)
        self.alert_dialog = None
        self.unread = 0
        self.catalogs = {}
        self.dialog = None
        self.symbol, self.span = None, feed.selection[1]
        self.quotes = {}
        self.stale = set()
        self.bars = []
        self.quote_errors = {}
        self.history_error = ""
        self.delays = {}
        self.streaming = False
        self.synced = {}
        self.setWindowTitle("自选行情  ·  美股 / 港股 / A 股")
        self.setWindowIcon(QIcon(glyph("app", 48)))
        self.setObjectName("window")
        self.setStyleSheet("QWidget#window {background: #f1f4f9;}")
        self.setMinimumSize(984, 664)
        self.resize(1250, 795)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._header())
        body = QHBoxLayout()
        body.setContentsMargins(20, 20, 20, 0)
        body.setSpacing(17)
        self.listing = Watchlist()
        self.listing.add.clicked.connect(self.add_dialog)
        self.listing.filtered.connect(self.filter_market)
        self.listing.remove_requested.connect(self.remove_stock)
        self.listing.pin_requested.connect(self.pin_stock)
        self.listing.alert_requested.connect(self.open_alerts)
        self.listing.drag.moved.connect(self.move_stock)
        self.listing.group.buttonClicked.connect(lambda button: self.select(button.symbol, self.span))
        self.portfolio = Portfolio(self.store.db, feed)
        self.portfolio.selected.connect(self.select_position)
        self.portfolio.alert_requested.connect(self.open_alerts)
        self.sidebar = QStackedWidget()
        self.sidebar.setMinimumWidth(350)
        self.sidebar.setMaximumWidth(435)
        self.sidebar.addWidget(self.listing)
        self.sidebar.addWidget(self.portfolio)
        body.addWidget(self.sidebar, 30)
        body.addWidget(self._right_side(), 70)
        root.addLayout(body, 1)

        self.banner = QPushButton()
        self.banner.setStyleSheet("background: #17489b; color: white; padding: 10px; border: none;")
        self.banner.setCursor(Qt.CursorShape.PointingHandCursor)
        self.banner.clicked.connect(lambda: self.open_alerts(self.symbol, True))
        self.banner.hide()
        self.dismiss = QTimer(self)
        self.dismiss.setSingleShot(True)
        self.dismiss.timeout.connect(self.banner.hide)
        root.addWidget(self.banner)

        foot = QHBoxLayout()
        foot.setContentsMargins(24, 0, 24, 0)
        self.notice = label("", 12, MUTED)
        self.notice.setFixedHeight(38)
        foot.addWidget(self.notice, 1)
        source = "演示数据，仅供界面预览" if feed.demo else "Tiger OpenAPI"
        self.source_label = label(source, 12, MUTED)
        self.source = source
        foot.addWidget(self.source_label)
        root.addLayout(foot)
        self.filter_market("")
        self.refresh_alerts()
        for market, info in MARKETS.items():
            if not self.feed.demo and (info.label, "") in self.stocks.values():
                self.feed.catalog_requests.put(market)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.consume)
        self.timer.start(100)
        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self.update_status)
        self.clock_timer.start(1000)
        restore_geometry(self.settings, "main", self)
        self.update_status()

    def _header(self):
        head = QFrame()
        head.setObjectName("header")
        head.setStyleSheet("#header {background: #121f36;}")
        head.setFixedHeight(70)
        layout = QHBoxLayout(head)
        layout.setContentsMargins(24, 0, 24, 0)
        layout.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(glyph("app", 36))
        layout.addWidget(mark)
        self.pages = QButtonGroup(self)
        for index, name in enumerate(("自选行情", "我的持仓")):
            page = QPushButton(name)
            page.setCheckable(True)
            page.setChecked(index == 0)
            page.setFixedSize(97, 37)
            page.setFont(font(16, True))
            page.setCursor(Qt.CursorShape.PointingHandCursor)
            page.setStyleSheet("""
                QPushButton {color: #bdcce4; background: transparent; border: none; border-radius: 8px;}
                QPushButton:hover {background: #263955;}
                QPushButton:checked {background: #285fd5; color: white;}
            """)
            layout.addWidget(page)
            self.pages.addButton(page, index)
        self.pages.idClicked.connect(self.switch_page)
        self.subtitle = label("", 14, "#c1cde0")
        layout.addWidget(self.subtitle)
        layout.addStretch()
        self.status = label("", 13, "white")
        layout.addWidget(self.status)
        self.clock = label("", 14, "#c6d2e8")
        layout.addWidget(self.clock)
        self.alert_button = QPushButton()
        self.alert_button.setFixedHeight(34)
        self.alert_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.alert_button.setFont(font(13, True))
        self.alert_button.setToolTip("设置价格提醒、暂停规则或查看触发记录")
        self.alert_button.clicked.connect(lambda: self.open_alerts(self.symbol, bool(self.unread)))
        layout.addWidget(self.alert_button)
        self.refresh = QPushButton(QIcon(glyph("refresh", 16)), " 刷新")
        self.refresh.setIconSize(QSize(16, 16))
        self.refresh.setFixedSize(78, 34)
        self.refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh.setFont(font(13, True))
        self.refresh.setToolTip("刷新当前页面的行情、曲线和持仓 (F5)")
        self.refresh.setShortcut("F5")
        self.refresh.setStyleSheet("""
            QPushButton { background: #263955; border: 1px solid #3a4d69;
                          border-radius: 7px; color: white; }
            QPushButton:hover { background: #38506e; }
            QPushButton:disabled { color: #9fafc6; }
        """)
        self.refresh.clicked.connect(self.request_refresh)
        self.alert_button.setStyleSheet(self.refresh.styleSheet() + "QPushButton { padding: 0 12px; }")
        layout.addWidget(self.refresh)
        self.lock_button = self.session.control()
        layout.addWidget(self.lock_button)
        return head

    def _right_side(self):
        parent = panel()
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(25, 19, 23, 15)
        layout.setSpacing(0)
        self.detail = Detail()
        layout.addWidget(self.detail)
        self.position_detail = PositionDetail()
        self.position_detail.edit.clicked.connect(lambda: self.portfolio.edit(self.portfolio.current()))
        self.position_detail.delete.clicked.connect(lambda: self.portfolio.delete(self.portfolio.current()))
        self.position_detail.hide()
        layout.addWidget(self.position_detail)
        layout.addSpacing(14)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background: {BORDER};")
        layout.addWidget(divider)
        layout.addSpacing(15)
        tools = QHBoxLayout()
        tools.setSpacing(9)
        tools.addWidget(label("价格走势", 17, bold=True))
        self.resolution = label(self.span.resolution, 12, MUTED)
        tools.addWidget(self.resolution)
        tools.addStretch()
        self.periods = QButtonGroup(self)
        strip = QFrame()
        strip.setObjectName("strip")
        strip.setStyleSheet(f"""
            #strip {{ background: #f1f4fa; border-radius: 9px; }}
            QPushButton {{ border: none; border-radius: 6px; color: #526582; padding: 0 10px; }}
            QPushButton:hover {{ background: #e2e9f6; color: {INK}; }}
            QPushButton:checked {{ background: {BLUE}; color: white; }}
        """)
        buttons = QHBoxLayout(strip)
        buttons.setContentsMargins(3, 3, 3, 3)
        buttons.setSpacing(1)
        for i, span in enumerate(RANGES):
            button = QPushButton(span.label)
            button.setCheckable(True)
            button.setChecked(span == self.span)
            button.setFixedHeight(29)
            button.setMinimumWidth(46)
            button.setFont(font(13, True))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(f"{span.label}  ·  {span.resolution}  ·  前复权")
            self.periods.addButton(button, i)
            buttons.addWidget(button)
        self.periods.idClicked.connect(lambda i: self.select(self.symbol, RANGES[i]))
        tools.addWidget(strip)
        layout.addLayout(tools)
        layout.addSpacing(5)
        self.summary = PlotSummary()
        layout.addWidget(self.summary)
        self.chart = Chart()
        layout.addWidget(self.chart, 1)
        return parent

    def switch_page(self, index):
        if bool(index) == self.in_portfolio:
            return
        self.in_portfolio = bool(index)
        self.sidebar.setCurrentIndex(index)
        self.detail.setVisible(not self.in_portfolio)
        self.position_detail.setVisible(self.in_portfolio)
        self.portfolio.activate(self.in_portfolio)
        if not self.in_portfolio:
            self.update_symbols()
            row = self.listing.group.checkedButton()
            self.select(row.symbol if row else None, self.span)

    def select_position(self):
        if self.in_portfolio:
            self.update_symbols()
            holding = self.portfolio.current()
            self.select(holding.symbol if holding else None, self.span)

    def update_symbols(self):
        codes = dict.fromkeys([*self.stocks, *self.alerts.active])
        if self.in_portfolio:
            codes.update((row.symbol, None) for row in self.portfolio.holdings())
        self.feed.set_symbols(codes)
        self.stale.intersection_update(codes)
        for code in self.quotes.keys() - codes.keys():
            self.quotes.pop(code)

    def alert_symbols(self):
        symbols = dict(self.stocks)
        for row in self.portfolio.manual + self.portfolio.broker:
            symbols.setdefault(row.symbol, ("", ""))
        for rule in self.alerts.rules:
            symbols.setdefault(rule.symbol, ("", ""))
        return symbols

    def filter_market(self, market, preferred=None):
        self.update_symbols()
        current = self.listing.group.checkedButton()
        selected = self.listing.populate(self.stocks, market, preferred or (current and current.symbol),
                                         self.store.pinned())
        self.listing.update_quotes(self.quotes, self.delays)
        if not self.in_portfolio:
            self.select(selected, self.span)

    def move_stock(self, symbol, index):
        self.change_order(symbol, lambda: self.store.move(symbol, index, self.listing.market))

    def pin_stock(self, symbol, pinned):
        self.change_order(symbol, lambda: self.store.set_pinned(symbol, pinned))

    def change_order(self, symbol, save):
        try:
            save()
            self.stocks = self.store.stocks()
            self.listing.apply_order(self.stocks, self.store.pinned(), symbol)
        except sqlite3.Error as exc:
            QMessageBox.warning(self, "保存自选顺序失败", str(exc))

    def open_alerts(self, symbol, history=False):
        self.banner.hide()
        if self.alert_dialog:
            self.alert_dialog.raise_()
            return
        dialog = AlertDialog(self, symbol, history)
        self.alert_dialog = dialog
        dialog.changed.connect(self.refresh_alerts)
        dialog.tabs.currentChanged.connect(self.read_alerts)
        self.read_alerts(dialog.tabs.currentIndex())
        dialog.finished.connect(lambda: setattr(self, "alert_dialog", None))
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()

    def read_alerts(self, tab):
        if tab == 1:
            self.unread = 0
            self.banner.hide()
            self.update_alert_button()

    def update_alert_button(self):
        count = sum(len(rules) for rules in self.alerts.active.values())
        normal = f"提醒 · {count}" if count else "价格提醒"
        self.alert_button.setText(f"新提醒 · {self.unread}" if self.unread else normal)

    def refresh_alerts(self):
        self.update_symbols()
        self.update_alert_button()
        for symbol in self.alerts.active:
            if symbol in self.quotes:
                self.observe(self.quotes[symbol])

    def observe(self, quote):
        if not self.feed.demo:
            try:
                self.alerts.observe(quote, bool(self.delays.get(market_of(quote.symbol))))
            except sqlite3.Error:
                self.quote_errors[market_of(quote.symbol)] = "提醒记录保存失败，请检查自选数据库"

    def notify_alert(self, title, message):
        private = self.session.locked or self.session.clock() >= self.session.deadline
        if private:
            title, message = "自选行情 · 价格提醒", "有新的提醒，解锁后可查看详情。"
        else:
            self.banner.setText(f"{title}    {message}    ·    查看记录")
            self.banner.show()
            self.dismiss.start(15000)
        if self.alert_dialog:
            self.alert_dialog.reload_log()
        if private or not self.alert_dialog or self.alert_dialog.tabs.currentIndex() != 1:
            self.unread += 1
            self.update_alert_button()
        QApplication.alert(self, 10000)
        command = shutil.which("notify-send")
        if command:
            QProcess.startDetached(command, ["-a", "自选行情", "-t", "10000", title, message])

    def add_dialog(self):
        if self.dialog is not None:
            self.dialog.raise_()
            return
        market = self.listing.market or market_of(self.symbol)
        self.dialog = StockDialog(self, market, self.stocks, self.catalogs)
        self.dialog.requested.connect(self.feed.catalog_requests.put)
        self.dialog.finished.connect(self.finish_add)
        self.dialog.switch(market)
        self.dialog.open()

    def finish_add(self, accepted):
        dialog, self.dialog = self.dialog, None
        dialog.deleteLater()
        if not accepted:
            return
        try:
            code = self.store.add(dialog.market, dialog.symbol, dialog.name)
            self.stocks = self.store.stocks()
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "添加失败", str(exc))
            return
        self.filter_market(dialog.market if self.listing.market else "", code)

    def remove_stock(self, symbol):
        message = f"从自选中移除 {symbol} 吗？"
        if any(r.symbol == symbol for r in self.alerts.rules):
            message += "\n该股票的提醒规则也会一同移除。"
        if QMessageBox.question(self, "移除自选", message,
                                defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.remove(market_of(symbol), symbol)
            self.stocks = self.store.stocks()
        except sqlite3.Error as exc:
            QMessageBox.warning(self, "移除失败", str(exc))
            return
        self.quotes.pop(symbol, None)
        self.alerts.reload()
        self.refresh_alerts()
        self.filter_market(self.listing.market)

    @property
    def key(self):
        return self.symbol, self.span.period

    def select(self, symbol, span):
        if self.key != (symbol, span.period):
            self.bars = []
            self.history_error = ""
        self.symbol, self.span = symbol, span
        self.resolution.setText(span.resolution)
        self.feed.select(symbol, span)
        self.update_plot()
        self.update_status()

    def request_refresh(self):
        self.refresh.setDisabled(True)
        QTimer.singleShot(1500, lambda: self.refresh.setEnabled(True))
        self.feed.select(self.symbol, self.span, force=True)
        if self.in_portfolio and self.portfolio.target:
            self.portfolio.sync.request(self.portfolio.target)
        self.notice.setText("正在刷新行情和历史曲线…")

    def consume(self):
        changed = False
        while not self.feed.output.empty():
            event, *payload = self.feed.output.get()
            if event == "catalog":
                market, names = payload
                catalog = {}
                for symbol, name in names.items():
                    try:
                        catalog[normalize(market, symbol)] = name or ""
                    except ValueError:
                        continue
                self.catalogs[market] = catalog
                try:
                    if self.store.fill_names(market, self.stocks, catalog):
                        self.stocks = self.store.stocks()
                        self.filter_market(self.listing.market)
                except sqlite3.Error:
                    self.quote_errors[market] = "未能保存股票名称，请检查自选数据库"
                if self.dialog and self.dialog.market == market:
                    self.dialog.results()
                continue
            changed = True
            if event == "positions":
                self.portfolio.receive(*payload)
            elif event == "quotes":
                updates, reason, market = payload
                symbols = self.feed.symbols_in(market)
                if bool(reason) != bool(self.delays.get(market)):
                    for code in symbols:
                        self.quotes.pop(code, None)
                self.delays[market] = reason
                self.synced[market] = datetime.now(MARKETS[market].zone)
                received = {q.symbol for q in updates}
                missing = [s for s in symbols if s not in received]
                self.stale.difference_update(received)
                self.stale.update(missing)
                self.quote_errors[market] = ("未收到报价 · " + "、".join(missing[:4])) if missing else ""
                for q in updates:
                    if q.symbol in self.feed.symbols:
                        self.quotes[q.symbol] = merge_quote(self.quotes.get(q.symbol), q)
                        self.observe(q)
            elif event == "tick":
                q = payload[0]
                if q.symbol in self.feed.symbols and not self.delays.get(market_of(q.symbol)):
                    self.stale.discard(q.symbol)
                    self.quotes[q.symbol] = merge_quote(self.quotes.get(q.symbol), q)
                    self.observe(q)
                    self.streaming = True
            elif event == "minutes":
                try:
                    self.alerts.seed(*payload)
                except sqlite3.Error:
                    self.quote_errors[market_of(payload[0])] = "提醒记录保存失败，请检查自选数据库"
            elif event == "stream":
                self.streaming = payload[0]
            elif event == "history":
                key, bars, error = payload
                if key == self.key:
                    self.bars, self.history_error = bars, error
            elif event == "init_error":
                self.stale.update(self.feed.symbols)
                self.quote_errors = dict.fromkeys(MARKETS, payload[0])
                self.history_error = payload[0]
            elif event == "quote_error":
                self.stale.update(self.feed.symbols_in(payload[1]))
                self.quote_errors[payload[1]] = payload[0]
        if changed:
            self.listing.update_quotes(self.quotes, self.delays)
            self.update_plot()
            self.update_status()

    def update_plot(self):
        quote = self.quotes.get(self.symbol)
        if self.in_portfolio:
            self.portfolio.revalue(self.quotes, self.delays, self.stale)
            self.position_detail.display(self.portfolio.current(), self.portfolio.holdings())
        else:
            self.detail.display(self.symbol, quote, self.stocks.get(self.symbol))
        data = series(self.bars, self.span, quote)
        self.summary.display(data)
        message = self.history_error or "正在加载历史曲线…"
        empty = "请选择或添加持仓" if self.in_portfolio else "暂无自选股票"
        self.chart.display(data, self.span, message if self.symbol else empty)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "source_label"):
            self.update_status()

    def update_status(self):
        market = market_of(self.symbol) if self.symbol else self.listing.market or "US"
        info = MARKETS[market]
        now = datetime.now(info.zone)
        compact = self.width() < 1080
        stamp = now.strftime("%H:%M:%S" if compact else "%m/%d   %H:%M:%S")
        self.clock.setText(f"{info.clock}   {stamp}")
        count = f"{len(self.portfolio.holdings())} 笔" if self.in_portfolio else f"{len(self.stocks)} 只"
        market_label = f"{info.label}  ·  {info.currency}    /    " if self.symbol else ""
        self.subtitle.setText(f"{info.label}  ·  {info.currency}" if compact and self.symbol
                              else market_label + f"共 {count}")
        self.source_label.setText(self.source + f"   ·   常规交易时段   ·   {info.clock}时间")
        delay = self.delays.get(market, "")
        error = self.quote_errors.get(market, "")
        sync = self.synced.get(market)
        if not self.symbol:
            state, color = "未选择持仓" if self.in_portfolio else "暂无自选", "#b9c8e0"
        elif self.feed.demo:
            state, color = "模拟行情", "#ffc96d"
        elif delay:
            state, color = "延迟约 15 分钟", "#ffc96d"
        elif error:
            state, color = "行情异常", "#ffb482"
        elif self.streaming and self.symbol in self.feed.live[market]:
            state, color = "推送已连接", "#56dfbf"
        elif sync:
            state, color = "快照 · 5 秒", "#96bcff"
        else:
            state, color = "连接中", "#b9c8e0"
        if self.in_portfolio and self.symbol and not self.feed.demo:
            state = "行情 · " + state
        self.status.setText(f'<span style="color:{color}">●　{state}</span>')
        self.status.setToolTip(delay)
        style = f"color: {MUTED};"
        if not self.symbol:
            hint = ("点击「＋ 手动添加」录入其他平台的持仓" if self.in_portfolio
                    else "点击「＋ 添加」或按 Ctrl+N 添加股票")
        elif error or self.history_error:
            hint = error or self.history_error
            if self.history_error and self.bars and not error:
                hint = "曲线暂用缓存，" + hint
            if error and self.symbol in self.quotes:
                hint += "（保留已收报价）"
            style = "color: #ac520a;"
        else:
            hint = delay or (f"快照更新于 {sync:%H:%M:%S}" if sync else "正在连接…")
            if self.chart.bars:
                first, last = self.chart.bars[0], self.chart.bars[-1]
                dates = first.at.strftime("%Y.%m.%d")
                if last.at.date() != first.at.date():
                    dates += f" — {last.at:%Y.%m.%d}"
                hint += f"     /     {dates}    前复权"
        if self.notice.styleSheet() != style:
            self.notice.setStyleSheet(style)
        self.notice.setText(hint)

    def closeEvent(self, event):
        if not self.session.locked:
            save_geometry(self.settings, "main", self)
        self.session.stop()
        self.timer.stop()
        self.clock_timer.stop()
        self.portfolio.sync.close()
        self.feed.close()
        self.store.close()
        super().closeEvent(event)


def run(demo, claim):
    app = QApplication([])
    app.setStyle("Fusion")
    app.setFont(font(14))
    settings = QSettings("TigerWatch", "Desktop")
    try:
        store = WatchlistDB(demo=demo)
        if not login(store.db, settings):
            store.close()
            return 0
        feed = Feed(demo=demo, claim=claim)
        window = Window(feed, store, settings)
    except (sqlite3.Error, ValueError) as exc:
        QMessageBox.critical(None, "无法打开自选数据库", str(exc))
        return 1
    window.show()
    feed.start()
    return app.exec()
