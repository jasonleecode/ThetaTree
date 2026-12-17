"""Quote list and detail widgets."""
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFontMetrics, QPainter
from PyQt6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLabel,
                             QMenu, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from market import MARKETS, exchange, market_of
from row_drag import RowDrag
from style import (
    BLUE, BORDER, CENTER, DOWN, INK, MUTED, RIGHT, UP, box, font, glyph,
    line, number, pct, text, tone, volume,
)


def label(title, size, color=INK, bold=False):
    widget = QLabel(title)
    widget.setFont(font(size, bold))
    widget.setStyleSheet(f"color: {color};")
    return widget


def panel():
    widget = QFrame()
    widget.setObjectName("panel")
    widget.setStyleSheet(f"QFrame#panel {{background: white; border: 1px solid {BORDER};border-radius: 15px;}}")
    return widget


def fit(value, size, width, bold=False):
    return QFontMetrics(font(size, bold)).elidedText(value, Qt.TextElideMode.ElideRight, max(0, width))


class StockRow(QAbstractButton):
    def __init__(self, symbol, name):
        super().__init__()
        self.symbol = symbol
        self.name = name
        self.market = market_of(symbol)
        self.mark = glyph(name if symbol.isdigit() else symbol, 34)
        self.quote = None
        self.delayed = False
        self.pinned = False
        self.setMinimumHeight(58)
        self.setMaximumHeight(84)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setCheckable(True)
        self.setAccessibleName(f"{symbol} {name}")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.set_quote(None, False)

    def set_quote(self, quote, delayed):
        self.quote = quote
        self.delayed = delayed
        hint = f"{self.symbol}  {self.name}"
        if quote:
            hint += f"   {quote.at:%Y-%m-%d %H:%M:%S %Z}"
        if delayed:
            hint += " · 延迟约 15 分钟"
        self.setToolTip(hint + "\n按住左键拖动排序 · 右键置顶或移除")
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        mid = h // 2
        if self.isChecked():
            box(p, (0, 2, w, h - 4), "#eaf1ff", 10)
            box(p, (0, mid - 15, 3, 30), BLUE, 1.5)
        elif self.underMouse() or self.hasFocus():
            box(p, (0, 2, w, h - 4), "#f5f8fd", 10)
        if self.underMouse():
            for x in (4, 7):
                for y in (-4, 0, 4):
                    box(p, (x, mid + y, 2, 2), "#95a7c2", 1)
        p.drawPixmap(10, mid - 17, self.mark)
        if self.pinned:
            box(p, (31, mid + 3, 18, 18), "white", 9)
            box(p, (32, mid + 4, 16, 16), BLUE, 8)
            text(p, (32, mid + 3, 16, 17), "顶", 10, "white", True, CENTER)
        width = w - 228
        code = fit(self.symbol, 15, width - (20 if self.delayed else 0), True)
        text(p, (53, mid - 23, width, 23), code,
             15, BLUE if self.isChecked() else INK, True)
        if self.delayed:
            x = 58 + p.fontMetrics().horizontalAdvance(code)
            box(p, (x, mid - 19, 16, 16), "#fff1d7", 3)
            text(p, (x, mid - 20, 16, 17), "延", 11, "#98600d", True, CENTER)
        badge, color = {"US": ("美", "#4067aa"), "HK": ("港", "#a9581c"), "CN": ("A", "#9862b1")}[self.market]
        box(p, (53, mid + 4, 16, 16), "#15" + color[1:], 3)
        text(p, (53, mid + 3, 16, 17), badge, 11, color, True, CENTER)
        text(p, (73, mid + 1, width + 20, 21), fit(self.name, 12, width + 20), 12, MUTED)
        change = self.quote.percent if self.quote else None
        price = number(self.quote.price) if self.quote else "—"
        text(p, (w - 176, mid - 14, 77, 28), price, 14 if len(price) >= 8 else 16, INK, True, RIGHT)
        bg = "#ffebee" if change and change > 0 else "#e1f6ef" if change and change < 0 else "#f0f3f8"
        rect = (w - 88, mid - 14, 75, 28)
        box(p, rect, bg, 6)
        text(p, rect, pct(change), 14, tone(change), True, CENTER)

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()


class ListHead(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(32)

    def paintEvent(self, event):
        p = QPainter(self)
        w = self.width()
        text(p, (15, 0, 90, 30), "股票 / ETF", 12, MUTED)
        text(p, (w - 180, 0, 78, 30), "最新价", 12, MUTED, align=RIGHT)
        text(p, (w - 88, 0, 75, 30), "涨跌幅", 12, MUTED, align=CENTER)
        line(p, 10, 31, w - 10, 31, BORDER)


class Watchlist(QFrame):
    remove_requested = pyqtSignal(str)
    pin_requested = pyqtSignal(str, bool)
    alert_requested = pyqtSignal(str)
    filtered = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("watchlist")
        self.setStyleSheet(f"""
            #watchlist {{background: white; border: 1px solid {BORDER}; border-radius: 15px;}}
            #tabs QPushButton {{border: none; background: transparent; color: {MUTED}; border-radius: 6px;}}
            #tabs QPushButton:hover {{background: #f2f6ff;}}
            #tabs QPushButton:checked {{background: #eaf1ff; color: {BLUE};}}
            #add {{border: none; color: {BLUE}; background: #edf3ff; border-radius: 7px;}}
            #add:hover {{background: #dce8ff;}}
            QScrollBar:vertical {{background: #f5f7fc; width: 6px; border-radius: 3px;}}
            QScrollBar::handle:vertical {{background: #c5d0e2; min-height: 28px; border-radius: 3px;}}
            QScrollBar::add-line, QScrollBar::sub-line {{height: 0px;}}
        """)
        self.setMinimumWidth(350)
        self.setMaximumWidth(435)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 10)
        layout.setSpacing(2)
        head = QHBoxLayout()
        head.setContentsMargins(10, 0, 8, 0)
        title = label("自选行情", 18, bold=True)
        title.setFixedHeight(42)
        head.addWidget(title)
        head.addStretch()
        self.count = label("", 12, MUTED)
        head.addWidget(self.count)
        head.addSpacing(5)
        self.add = QPushButton("＋ 添加")
        self.add.setObjectName("add")
        self.add.setFixedSize(74, 30)
        self.add.setFont(font(13, True))
        self.add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add.setToolTip("添加自选股票 (Ctrl+N)")
        self.add.setShortcut("Ctrl+N")
        head.addWidget(self.add)
        layout.addLayout(head)
        tabs = QWidget()
        tabs.setObjectName("tabs")
        strip = QHBoxLayout(tabs)
        strip.setContentsMargins(5, 0, 5, 1)
        strip.setSpacing(4)
        self.buttons = {}
        self.filter_group = QButtonGroup(self)
        self.market = ""
        for key in ("", *MARKETS):
            button = QPushButton(MARKETS[key].label if key else "全部")
            button.setCheckable(True)
            button.setChecked(not key)
            button.setFixedHeight(29)
            button.setFont(font(13, True))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _, market=key: self.filtered.emit(market))
            strip.addWidget(button)
            self.filter_group.addButton(button)
            self.buttons[key] = button
        layout.addWidget(tabs)
        layout.addWidget(ListHead())
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setStyleSheet("background: white;")
        self.items = QVBoxLayout(holder)
        self.items.setContentsMargins(0, 0, 0, 0)
        self.items.setSpacing(1)
        self.items.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.empty = label("暂无自选，点击「＋ 添加」", 14, MUTED)
        self.empty.setAlignment(CENTER)
        self.empty.setFixedHeight(110)
        self.items.addWidget(self.empty)
        self.scroll.setWidget(holder)
        self.scroll.verticalScrollBar().rangeChanged.connect(
            lambda: QTimer.singleShot(0, self.reveal)
        )
        layout.addWidget(self.scroll, 1)
        self.group = QButtonGroup(self)
        self.rows = {}
        self.drag = RowDrag(self)

    def populate(self, stocks, market, current, pinned):
        self.drag.cancel()
        self.market = market
        self.buttons[market].setChecked(True)
        for row in self.rows.values():
            self.group.removeButton(row)
            self.items.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.rows.clear()
        for symbol, (name, _) in stocks.items():
            if market and market_of(symbol) != market:
                continue
            row = StockRow(symbol, name)
            row.pinned = symbol in pinned
            row.installEventFilter(self.drag)
            self.rows[symbol] = row
            self.group.addButton(row)
            self.items.addWidget(row, 1)
            row.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            row.customContextMenuRequested.connect(lambda pos, r=row: self.context(r, pos))
        self.empty.setVisible(not self.rows)
        selected = current if current in self.rows else next(iter(self.rows), None)
        if selected:
            self.rows[selected].setChecked(True)
            QTimer.singleShot(0, self.reveal)
        return selected

    def apply_order(self, stocks, pinned, symbol):
        # Keep the checked row, chart, and quote widgets alive while reordering.
        self.rows = {s: self.rows[s] for s in stocks if s in self.rows}
        row = self.rows[symbol]
        row.pinned = symbol in pinned
        self.items.removeWidget(row)
        # Item zero is the hidden empty-list message.
        self.items.insertWidget(1 + list(self.rows).index(symbol), row, 1)
        self.items.activate()
        row.update()
        self.scroll.ensureWidgetVisible(row, 0, 5)

    def reveal(self):
        row = self.group.checkedButton()
        if row:
            self.scroll.ensureWidgetVisible(row, 0, 5)

    def context(self, row, pos):
        menu = QMenu(self)
        pin = menu.addAction("取消置顶" if row.pinned else "置顶")
        alert = menu.addAction("设置提醒…")
        menu.addSeparator()
        remove = menu.addAction(f"从自选移除 {row.symbol}")
        action = menu.exec(row.mapToGlobal(pos))
        if action == pin:
            self.pin_requested.emit(row.symbol, not row.pinned)
        elif action == alert:
            self.alert_requested.emit(row.symbol)
        elif action == remove:
            self.remove_requested.emit(row.symbol)
        menu.deleteLater()

    def update_quotes(self, quotes, delays):
        changes = []
        for symbol, row in self.rows.items():
            q = quotes.get(symbol)
            delayed = bool(delays.get(row.market))
            if q != row.quote or row.delayed != delayed:
                row.set_quote(q, delayed)
            if q and q.percent is not None:
                changes.append(q.percent)
        up, down = sum(d > 0 for d in changes), sum(d < 0 for d in changes)
        summary = f'<b style="color:{UP}">{up} 涨</b>　<b style="color:{DOWN}">{down} 跌</b>'
        self.count.setText(summary if changes else f"{len(self.rows)} 只")


class Detail(QWidget):
    def __init__(self):
        super().__init__()
        self.symbol = None
        self.quote = None
        self.setFixedHeight(125)

    def display(self, symbol, quote, names):
        self.names = names
        self.symbol = symbol
        self.quote = quote
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        q = self.quote
        if not self.symbol:
            text(p, (0, 0, w, 120), "选择或添加一只股票查看行情", 18, MUTED, align=CENTER)
            return
        info = exchange(self.symbol)
        name, full_name = self.names
        start = max(238, int(w * 0.4))
        text(p, (0, 0, start - 8, 34), self.symbol, 25, INK, True)
        offset = p.fontMetrics().horizontalAdvance(self.symbol) + 11
        text(p, (offset, 2, start - offset - 8, 32), fit(name, 16, start - offset - 8, True), 16, MUTED, True)
        desc = f"{info.label}  ·  {info.currency}" + (f"  ·  {full_name}" if full_name else "")
        text(p, (0, 33, start - 10, 22), fit(desc, 13, start-10), 13, MUTED)
        price = number(q.price) if q else "—"
        text(p, (0, 55, 245, 43), price, 36, INK, True)
        diff = q.price - q.prev if q and q.prev else None
        delta = f"{diff:+.2f}    {pct(q.percent)}" if diff is not None else "—"
        text(p, (1, 97, 235, 25), delta, 16, tone(diff), True)

        col = (w - start) / 3
        values = [number(v) for v in (q.opening, q.prev, q.high, q.low)] if q else ["—"] * 4
        data = [
            ("今开", values[0]), ("最高", values[2]), ("成交量", volume(q.volume) if q else "—"),
            ("昨收", values[1]), ("最低", values[3]),
            (f"成交时间 · {info.clock}", q.at.strftime("%m/%d %H:%M:%S" if col >= 119 else "%m/%d %H:%M") if q else "—"),
        ]
        for i, (key, val) in enumerate(data):
            x, y = start + col * (i % 3), 7 + i // 3 * 58
            text(p, (x, y, col, 22), key, 12, MUTED)
            text(p, (x, y + 22, col, 25), val, 15 if col >= 104 else 13, INK, True)


class PlotSummary(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(29)
        self.values = []

    def display(self, bars):
        self.values = []
        if bars:
            result = (bars[-1].price / bars[0].price - 1) * 100
            self.values = [
                ("区间涨跌", pct(result), tone(result)),
                ("最高", number(max(bar.high or bar.price for bar in bars)), INK),
                ("最低", number(min(bar.low or bar.price for bar in bars)), INK),
            ]
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        x = 0
        for key, val, color in self.values:
            text(p, (x, 0, 60, 28), key, 12, MUTED)
            x += p.fontMetrics().horizontalAdvance(key) + 8
            text(p, (x, 0, 100, 28), val, 14, color, True)
            x += p.fontMetrics().horizontalAdvance(val) + 21
