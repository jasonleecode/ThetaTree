"""Portfolio view. A holding is selected by source and record, not by ticker alone."""
from datetime import datetime
import sqlite3

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QPushButton, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from market import MARKETS, exchange, market_of
from positions import Holding, ManualPositions, PositionSync
from style import BLUE, BORDER, CENTER, INK, MUTED, RIGHT, box, font, number, text, tone
from widgets import fit, label


def precise(n):
    if n is None:
        return "—"
    value = format(n, ",f")
    return value.rstrip("0").rstrip(".") if "." in value else value


def signed(n):
    return f"{n:+,.2f}" if n else number(n)


def price_text(n):
    if n is None:
        return "—"
    rounded = round(n, 4 if abs(n) >= 1 else 8)
    return number(rounded) if rounded == round(rounded, 2) else precise(rounded)


def source_name(row):
    return row.platform if row.local_id is None else f"手动 · {row.platform}"


def button(name, primary=False):
    widget = QPushButton(name)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setFont(font(13, True))
    widget.setFixedHeight(32)
    widget.setStyleSheet(f"""
        QPushButton {{border: none; padding: 0 12px; border-radius: 7px;
                     background: {BLUE if primary else '#edf3ff'}; color: {'white' if primary else BLUE};}}
        QPushButton:hover {{background: {'#194fc5' if primary else '#dce8ff'};}}
    """)
    return widget


class ManualDialog(QDialog):
    def __init__(self, parent, row=None):
        super().__init__(parent)
        self.local_id = row.local_id if row else None
        self.records = parent.records
        self.saved_id = None
        self.setWindowTitle("编辑手动持仓" if row else "添加手动持仓")
        self.setMinimumWidth(444)
        self.setStyleSheet(f"""
            QDialog {{background: white;}}
            QLineEdit, QComboBox {{border: 1px solid #d7dfed; border-radius: 6px;
                background: #fbfcff; color: {INK}; padding: 0 10px; min-height: 36px;}}
            QLineEdit:focus, QComboBox:focus {{border-color: {BLUE};}}
            QComboBox QLineEdit {{border: none; padding: 0; min-height: 30px;}}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        layout.addWidget(label(self.windowTitle(), 21, bold=True))
        note = ("演示记录仅本次有效，关闭窗口后清除。" if parent.sync.demo
                else "仅保存在本机，不会向交易平台提交操作。")
        layout.addWidget(label(note, 13, MUTED))
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(11)
        layout.addLayout(grid)
        self.platform = QComboBox()
        self.platform.setEditable(True)
        self.platform.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.platform.addItems(list(dict.fromkeys(p.platform for p in parent.manual)))
        self.platform.setCurrentText(row.platform if row else parent.platform_filter() or "")
        self.platform.lineEdit().setPlaceholderText("如 富途、盈透 或账户简称")
        self.market = QComboBox()
        for key, info in MARKETS.items():
            self.market.addItem(f"{info.label}  ·  {info.currency}", key)
        self.market.setCurrentIndex(self.market.findData(market_of(row.symbol) if row else "US"))
        self.symbol = QLineEdit(row.symbol if row else "")
        self.quantity = QLineEdit(format(row.quantity, "f") if row else "")
        self.quantity.setPlaceholderText("支持碎股，空头填负数")
        self.cost = QLineEdit(format(row.cost, "f") if row else "")
        self.salable = QLineEdit(format(row.salable, "f") if row and row.salable is not None else "")
        self.salable.setPlaceholderText("选填，未知可留空")
        fields = (("交易平台", self.platform), ("股票市场", self.market), ("股票代码", self.symbol),
                  ("持仓数量", self.quantity), ("每股平均成本", self.cost), ("可卖数量", self.salable))
        for i, (title, field) in enumerate(fields):
            grid.addWidget(label(title, 14, INK, True), i, 0)
            grid.addWidget(field, i, 1)
        self.market.currentIndexChanged.connect(self.describe)
        self.describe()
        self.error = label("", 13, "#b53744")
        self.error.setWordWrap(True)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.hide()
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = button("取消")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.save = button("保存持仓", True)
        self.save.setDefault(True)
        self.save.clicked.connect(self.submit)
        actions.addWidget(self.save)
        layout.addLayout(actions)

    def describe(self):
        market = self.market.currentData()
        self.symbol.setPlaceholderText({"US": "如 AMD", "HK": "如 700 或 00700", "CN": "如 600519"}[market])
        self.cost.setPlaceholderText("每股价格 · " + MARKETS[market].currency)

    def submit(self):
        try:
            self.saved_id = self.records.save(
                self.platform.currentText(), self.market.currentData(), self.symbol.text(),
                self.quantity.text(), self.cost.text(), self.salable.text(), self.local_id,
            )
        except (ValueError, sqlite3.Error) as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.accept()


def total(positions, field):
    values = [getattr(p, field) for p in positions]
    return None if None in values else sum(values)


DATA = Qt.ItemDataRole.UserRole
BADGE = DATA + 1


class HoldingDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        item = index.data(DATA)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(option.rect.topLeft())
        w, h = option.rect.width(), option.rect.height()
        selected = option.state & QStyle.StateFlag.State_Selected
        split = int(w * 0.36)
        col = (w - split - 10) // 2
        if isinstance(item, Holding):
            if selected:
                box(painter, (0, 2, w, h - 4), "#eaf1ff", 9)
                box(painter, (0, 16, 3, 30), BLUE, 1)
            elif option.state & QStyle.StateFlag.State_MouseOver:
                box(painter, (0, 2, w, h - 4), "#f5f8fd", 9)
            badge = index.data(BADGE)
            code = fit(item.symbol, 16, split - (33 if badge else 12), True)
            text(painter, (11, 7, split - 12, 24), code, 16, BLUE if selected else INK, True)
            if badge:
                x = 16 + painter.fontMetrics().horizontalAdvance(code)
                box(painter, (x, 11, 16, 16), "#fff1d7", 3)
                text(painter, (x, 10, 16, 17), badge, 11, "#98600d", True, CENTER)
            text(painter, (11, 30, split - 12, 22), fit(source_name(item), 12, split - 12), 12, MUTED)
            qty = precise(item.quantity) + " 股"
            text(painter, (split, 31, col, 20), fit(qty, 12, col), 12, MUTED, align=RIGHT)
            if item.price is not None:
                text(painter, (split + col + 6, 31, col - 6, 20), fit(price_text(item.price), 12, col - 6),
                     12, MUTED, align=RIGHT)
            value, pnl = item.value, item.pnl
            y = 6
        else:
            currency, value, pnl = item
            box(painter, (0, 2, w, h - 4), "#f2f5fa", 6)
            text(painter, (11, 0, split - 11, h), f"{currency}  合计", 12, MUTED, True)
            y = (h - 25) / 2
        for i, (display, color) in enumerate(((number(value), INK), (signed(pnl), tone(pnl)))):
            size = 14 if len(display) <= 11 else 12
            text(painter, (split + i * col + 4, y, col - 4, 25), fit(display, size, col - 4, True),
                 size, color, True, RIGHT)
        painter.restore()


class PositionDetail(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(150)
        self.row = None
        self.edit = button("编辑")
        self.delete = button("删除")
        self.delete.setStyleSheet(self.delete.styleSheet().replace(BLUE, "#b53744"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch()
        for action in (self.edit, self.delete):
            layout.addWidget(action, 0, Qt.AlignmentFlag.AlignTop)
            action.hide()

    def display(self, row, holdings):
        self.row = row
        self.aggregate = ""
        manual = row is not None and row.local_id is not None
        self.edit.setVisible(manual)
        self.delete.setVisible(manual)
        if row:
            note = ("市值和浮动盈亏按最新行情估算。当日盈亏按现有股数与昨收估算，未计日内交易和费用。"
                    if manual else "来自老虎账户快照，行情曲线的更新时间可能不同。")
            same = [p for p in holdings if p.symbol == row.symbol]
            if len(same) > 1:
                self.aggregate = f"    /    {len(same)} 笔合计 {precise(total(same, 'quantity'))} 股"
            self.setToolTip(f"{row.symbol}  ·  {source_name(row)}{self.aggregate}\n"
                            f"每股成本 {precise(row.cost)} {row.currency}\n{note}")
        else:
            self.setToolTip("")
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        w = self.width()
        row = self.row
        if not row:
            text(p, (0, 0, w, 150), "选择一笔持仓查看明细", 18, MUTED, align=CENTER)
            return
        text(p, (0, 0, w, 32), row.symbol, 23, INK, True)
        start = p.fontMetrics().horizontalAdvance(row.symbol) + 12
        desc = f"{exchange(row.symbol).label} · {row.currency}    /    {source_name(row)}{self.aggregate}"
        manual = row.local_id is not None
        space = w - start - (128 if manual else 0)
        text(p, (start, 2, space, 30), fit(desc, 13, space), 13, MUTED)
        basis = abs(row.quantity * row.cost) if row.cost else None
        ratio = f"{row.pnl / basis * 100:+.2f}%" if basis and row.pnl is not None else "—"
        fields = [("持仓数量", precise(row.quantity), INK), ("每股成本", price_text(row.cost), INK),
                  ("行情最新价" if manual else "账户最新价", price_text(row.price), INK),
                  ("持仓市值", number(row.value), INK), ("可卖数量", precise(row.salable), INK),
                  ("当日盈亏 · 估算" if manual else "当日盈亏", signed(row.today), tone(row.today)),
                  ("浮动盈亏", signed(row.pnl), tone(row.pnl)), ("浮动盈亏率", ratio, tone(row.pnl))]
        col = w // 4
        for i, (title, value, color) in enumerate(fields):
            x, y = col * (i % 4), 41 + i // 4 * 56
            text(p, (x, y, col, 20), title, 12, MUTED)
            size = 17 if len(value) <= 11 else 13
            text(p, (x, y + 20, col - 4, 27), fit(value, size, col - 4, True), size, color, True)


class Portfolio(QFrame):
    selected = pyqtSignal()
    alert_requested = pyqtSignal(str)

    def __init__(self, db, feed):
        super().__init__()
        self.records = ManualPositions(db)
        self.sync = PositionSync(feed.output, feed.demo)
        self.manual = self.records.read()
        self.broker = []
        self.quotes = {}
        self.delays = {}
        self.stale = set()
        self.target = None
        self.generation = 0
        self.active = False
        self.synced = ""
        self.broker_paper = None
        self.dialog = None
        self.setObjectName("portfolio")
        self.setStyleSheet(f"""
            #portfolio {{background: white; border: 1px solid {BORDER}; border-radius: 15px;}}
            #source {{background: #f6f8fc; border: 1px solid {BORDER}; border-radius: 7px;
                      padding: 5px 9px; color: {INK};}}
            QListWidget {{background: white; border: none; outline: none;}}
            QScrollBar:vertical {{background: #f5f7fc; width: 6px; border-radius: 3px;}}
            QScrollBar::handle:vertical {{background: #c5d0e2; min-height: 28px; border-radius: 3px;}}
            QScrollBar::add-line, QScrollBar::sub-line {{height: 0px;}}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(11, 13, 11, 12)
        layout.setSpacing(7)
        head = QHBoxLayout()
        head.setContentsMargins(9, 0, 7, 0)
        head.addWidget(label("我的持仓", 18, bold=True))
        head.addStretch()
        self.add = button("＋ 手动添加")
        self.add.setShortcut("Ctrl+N")
        self.add.clicked.connect(lambda: self.edit())
        head.addWidget(self.add)
        layout.addLayout(head)
        self.source = QComboBox()
        self.source.setObjectName("source")
        self.source.setMaximumWidth(398)
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.sources("all")
        self.source.currentIndexChanged.connect(self.load)
        layout.addWidget(self.source)
        self.status = label("", 12, MUTED)
        self.status.setContentsMargins(8, 0, 0, 0)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        titles = QHBoxLayout()
        titles.setContentsMargins(11, 2, 10, 0)
        for i, name in enumerate(("证券 / 来源", "市值 / 股数", "浮盈 / 现价")):
            title = label(name, 12, MUTED)
            if i:
                title.setAlignment(RIGHT)
            titles.addWidget(title, 1)
        layout.addLayout(titles)
        self.list = QListWidget()
        self.list.setItemDelegate(HoldingDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(lambda: self.selected.emit())
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.context)
        layout.addWidget(self.list, 1)
        self.empty = label("暂无持仓", 14, MUTED)
        self.empty.setAlignment(CENTER)
        layout.addWidget(self.empty, 1)
        self.note = label("右键设置提醒 · 手动持仓按行情估算", 12, MUTED)
        self.note.setAlignment(CENTER)
        layout.addWidget(self.note)
        self.groups = {}

    def sources(self, mode):
        self.source.blockSignals(True)
        self.source.clear()
        for name, key in [("全部持仓  ·  老虎实盘 + 手动", "all"), ("老虎实盘", "live"),
                          ("老虎模拟", "paper"), ("全部手动持仓", "manual")]:
            self.source.addItem(name, key)
        for name in dict.fromkeys(p.platform for p in self.manual):
            self.source.addItem(f"手动  ·  {name}", "platform:" + name)
        self.source.setCurrentIndex(max(0, self.source.findData(mode)))
        self.source.blockSignals(False)

    def platform_filter(self):
        key = self.source.currentData()
        return key.removeprefix("platform:") if key.startswith("platform:") else ""

    def holdings(self):
        mode = self.source.currentData()
        if mode == "all":
            return self.broker + self.manual
        if mode in ("live", "paper"):
            return self.broker
        name = self.platform_filter()
        return [p for p in self.manual if not name or p.platform == name]

    def current(self):
        item = self.list.currentItem()
        row = item.data(DATA) if item else None
        return row if isinstance(row, Holding) else None

    def activate(self, enabled):
        self.active = enabled
        if enabled:
            self.load()
        else:
            self.target = None
            self.sync.request(None)

    def load(self, *_, preferred=None):
        mode = self.source.currentData()
        self.generation += 1
        paper = mode == "paper"
        target = (self.generation, paper) if self.active and mode in ("all", "live", "paper") else None
        if not target or paper != self.broker_paper:
            self.broker = []
            self.synced = ""
        self.broker_paper = paper if target else None
        self.target = target
        self.sync.request(target)
        self.status.setStyleSheet(f"color: {MUTED};")
        status = "正在同步老虎持仓…" if target else "本机记录 · 按最新行情估算"
        if self.synced:
            status += f"  ·  上次 {self.synced}"
        self.status.setText(status)
        self.empty.setText("正在读取持仓…" if target else "暂无手动持仓，点击「＋ 手动添加」")
        self.rebuild(preferred)

    def receive(self, target, rows, message):
        if target != self.target or not self.active:
            return
        if rows is None:
            message += f" · 沿用 {self.synced} 快照" if self.synced else " · 老虎持仓未加载"
            self.status.setStyleSheet("color: #ac520a;")
            self.status.setText(message)
            self.empty.setText("老虎持仓未更新，按 F5 重试")
            return
        self.synced = datetime.now().strftime("%H:%M:%S")
        self.broker = rows
        self.status.setStyleSheet("color: #ac520a;" if message else f"color: {MUTED};")
        self.status.setText(message or f"老虎同步于 {self.synced}  ·  每 30 秒刷新")
        self.empty.setText(message or "该账户暂无股票或 ETF 持仓")
        self.rebuild()

    def rebuild(self, preferred=None):
        current = self.current()
        key = preferred if preferred is not None else current.key if current else None
        offset = self.list.verticalScrollBar().value()
        self.list.blockSignals(True)
        self.list.clear()
        self.groups = {}
        selected = first = None
        rows = self.holdings()
        for market in MARKETS.values():
            group = [p for p in rows if p.currency == market.currency]
            if not group:
                continue
            header = QListWidgetItem(self.list)
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            header.setSizeHint(QSize(0, 36))
            items = []
            self.groups[market.currency] = (header, items)
            for row in group:
                item = QListWidgetItem(self.list)
                item.setSizeHint(QSize(0, 61))
                items.append((item, row))
                if first is None:
                    first = item
                if row.key == key:
                    selected = item
        self.revalue(self.quotes, self.delays, self.stale)
        if first is not None:
            self.list.setCurrentItem(selected or first)
            if selected and preferred is None:
                self.list.verticalScrollBar().setValue(offset)
            elif selected:
                self.list.scrollToItem(selected)
        self.list.blockSignals(False)
        self.list.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.selected.emit()

    def revalue(self, quotes, delays, stale):
        self.quotes = quotes
        self.delays = delays
        self.stale = stale
        for currency, (header, items) in self.groups.items():
            rows = []
            for item, base in items:
                row = base.quoted(quotes.get(base.symbol))
                rows.append(row)
                badge = ""
                if row.local_id is not None:
                    if row.symbol in stale:
                        badge = "旧" if row.price is not None else "缺"
                    elif delays.get(market_of(row.symbol)):
                        badge = "延"
                if item.data(DATA) != row or item.data(BADGE) != badge:
                    item.setData(BADGE, badge)
                    item.setData(DATA, row)
                    note = {"旧": " · 上次报价", "缺": " · 暂无报价", "延": " · 延迟约 15 分钟"}.get(badge, "")
                    item.setToolTip(f"{row.symbol} · {source_name(row)}\n{precise(row.quantity)} 股"
                                    f"   市值 {number(row.value)}   浮盈 {signed(row.pnl)} {currency}{note}")
            summary = (currency, total(rows, "value"), total(rows, "pnl"))
            if header.data(DATA) != summary:
                header.setData(DATA, summary)
                header.setToolTip(f"{currency} · 市值 {number(summary[1])}   浮盈 {signed(summary[2])}"
                                  "\n缺少任一笔估值时，对应合计显示为 —")

    def edit(self, row=None):
        if self.dialog or (row and row.local_id is None):
            return
        self.dialog = ManualDialog(self, row)
        self.dialog.finished.connect(self.finish_edit)
        self.dialog.open()

    def finish_edit(self, accepted):
        dialog, self.dialog = self.dialog, None
        dialog.deleteLater()
        if accepted:
            self.reload_manual(dialog.saved_id)

    def delete(self, row):
        if not row or row.local_id is None:
            return
        prompt = f"删除 {row.platform} 的 {row.symbol} 手动持仓？价格提醒将保留。"
        if QMessageBox.question(self, "删除手动持仓", prompt,
                                defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.records.delete(row.local_id)
        except sqlite3.Error as exc:
            QMessageBox.warning(self, "删除失败", str(exc))
            return
        self.reload_manual()

    def reload_manual(self, preferred=None):
        self.manual = self.records.read()
        mode = self.source.currentData()
        if preferred is not None and not any(p.local_id == preferred for p in self.holdings()):
            mode = "manual"
        elif self.platform_filter() and not self.holdings():
            mode = "manual"
        changed = mode != self.source.currentData()
        self.sources(mode)
        if changed:
            self.load(preferred=preferred)
        else:
            self.rebuild(preferred)

    def context(self, pos):
        item = self.list.itemAt(pos)
        if not item or not isinstance(item.data(DATA), Holding):
            return
        self.list.setCurrentItem(item)
        row = item.data(DATA)
        menu = QMenu(self)
        alert = menu.addAction("设置提醒…")
        edit = delete = None
        if row.local_id is not None:
            menu.addSeparator()
            edit = menu.addAction("编辑手动持仓…")
            delete = menu.addAction("删除手动持仓…")
        action = menu.exec(self.list.viewport().mapToGlobal(pos))
        if action == alert:
            self.alert_requested.emit(row.symbol)
        elif action and action == edit:
            self.edit(row)
        elif action and action == delete:
            self.delete(row)
        menu.deleteLater()
