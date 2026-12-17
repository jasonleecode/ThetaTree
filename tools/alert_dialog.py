"""Price alert editor and recent notifications."""
import sqlite3

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from alerts import DIRECTIONS, duration
from market import exchange
from style import BLUE, INK, MUTED, font
from widgets import label


class AlertDialog(QDialog):
    changed = pyqtSignal()

    def __init__(self, parent, symbol, history=False):
        super().__init__(parent)
        self.alerts = parent.alerts
        self.setWindowTitle("价格提醒")
        self.resize(660, 520)
        self.setMinimumSize(635, 462)
        self.setStyleSheet(f"""
            QDialog, QListWidget, QTabWidget::pane {{background: white;}}
            QComboBox, QDoubleSpinBox, QPushButton {{
                background: white; color: {INK}; border: 1px solid #d7dfed;
                border-radius: 6px; min-height: 32px; padding: 0 8px;
            }}
            QComboBox:focus, QDoubleSpinBox:focus {{border-color: {BLUE};}}
            QPushButton:hover {{background: #eff5ff; color: {BLUE};}}
            QPushButton#primary {{background: {BLUE};color: white; border: none; padding: 0 16px;}}
            QTabWidget::pane {{border: 1px solid #e1e7f0; border-radius: 6px;}}
            QTabBar::tab {{padding: 8px 15px; background: white; color: {MUTED};}}
            QTabBar::tab:selected {{color: {BLUE}; border-bottom: 2px solid {BLUE};}}
            QListWidget {{border: none;}}
            QListWidget::item {{border-bottom: 1px solid #edf1f7;}}
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 15)
        root.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(label("价格提醒", 21, bold=True))
        head.addStretch()
        self.stock = QComboBox()
        self.stock.setFixedWidth(280)
        for code, (name, _) in parent.alert_symbols().items():
            self.stock.addItem(f"{exchange(code).label}   {code}   {name}", code)
        if symbol:
            self.stock.setCurrentIndex(self.stock.findData(symbol))
        head.addWidget(self.stock)
        root.addLayout(head)
        self.period = QComboBox()
        for minutes in (5, 15, 30, 60, 120):
            self.period.addItem(duration(minutes), minutes)
        self.period.setCurrentIndex(2)
        self.direction = QComboBox()
        for key, title in DIRECTIONS.items():
            self.direction.addItem(title, key)
        self.metric = QComboBox()
        self.metric.addItem("涨跌幅", "percent")
        self.metric.addItem("价格变化", "price")
        self.value = QDoubleSpinBox()
        self.value.setRange(0.001, 999999)
        self.value.setSingleStep(0.5)
        self.value.setValue(3)
        self.value.setPrefix("≥  ")
        self.save = QPushButton("添加提醒")
        self.save.setObjectName("primary")
        self.save.clicked.connect(self.add_rule)
        self.save.setEnabled(self.stock.count() > 0)
        fields = QHBoxLayout()
        for name, widget, size in (("过去", self.period, 10), ("方向", self.direction, 11),
                                   ("指标", self.metric, 11), ("触发阈值", self.value, 16)):
            col = QVBoxLayout()
            col.addWidget(label(name, 12, MUTED))
            col.addWidget(widget)
            fields.addLayout(col, size)
        fields.addWidget(self.save, 0, Qt.AlignmentFlag.AlignBottom)
        root.addLayout(fields)
        self.hint = label("", 13, MUTED)
        root.addWidget(self.hint)
        self.tabs = QTabWidget()
        self.rules = QListWidget()
        self.log = QListWidget()
        for view, title in ((self.rules, "提醒规则"), (self.log, "触发记录")):
            view.setSelectionMode(QListWidget.SelectionMode.NoSelection)
            view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.tabs.addTab(view, title)
        root.addWidget(self.tabs, 1)
        note = "模拟模式不触发提醒" if parent.feed.demo else "程序运行时监测 · 午休不计时 · 不跨交易日 · 延迟行情会延后提醒"
        foot = QHBoxLayout()
        foot.addWidget(label(note, 12, MUTED), 1)
        done = QPushButton("完成")
        done.setAutoDefault(False)
        done.clicked.connect(self.accept)
        foot.addWidget(done)
        root.addLayout(foot)
        for combo in (self.stock, self.period, self.metric, self.direction):
            combo.currentIndexChanged.connect(self.describe)
        self.value.valueChanged.connect(self.describe)
        self.stock.currentIndexChanged.connect(self.reload)
        self.describe()
        self.reload()
        self.tabs.setCurrentIndex(int(history))

    def describe(self):
        symbol = self.stock.currentData()
        if not symbol:
            self.hint.setText("请先添加自选或持仓。")
            return
        percent = self.metric.currentData() == "percent"
        self.value.setDecimals(2 if percent else 3)
        self.value.setMinimum(0.01 if percent else 0.001)
        self.value.setSuffix(" %" if percent else " " + exchange(symbol).currency)
        side = {0: "上涨或下跌", 1: "上涨", -1: "下跌"}[self.direction.currentData()]
        self.hint.setStyleSheet(f"color: {MUTED};")
        self.hint.setText(f"{symbol} 相比 {self.period.currentText()}前{side}达到 "
                          f"{self.value.value():g}{self.value.suffix()} 时提醒，回到阈值内后重新监测。")

    def apply_change(self, change):
        try:
            change()
        except (sqlite3.Error, ValueError) as exc:
            self.hint.setStyleSheet("color: #bc3446;")
            self.hint.setText(str(exc))
            return
        self.describe()
        self.changed.emit()
        self.reload()
        self.tabs.setCurrentIndex(0)

    def add_rule(self):
        self.apply_change(lambda: self.alerts.add(
            self.stock.currentData(), self.period.currentData(), self.metric.currentData(),
            self.direction.currentData(), self.value.value(),
        ))

    def reload(self):
        self.rules.clear()
        rules = sorted(self.alerts.rules, key=lambda r: r.symbol != self.stock.currentData())
        self.tabs.setTabText(0, f"提醒规则  {len(rules)}")
        if not rules:
            self.rules.addItem("    暂无规则，选择上方条件后点击「添加提醒」。")
        for rule in rules:
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(12, 8, 12, 8)
            layout.addWidget(label(rule.symbol, 14, INK if rule.enabled else MUTED, True))
            layout.addWidget(label(rule.description(), 13, INK if rule.enabled else MUTED), 1)
            state = "已开启" if rule.enabled else "已暂停"
            layout.addWidget(label(state, 12, BLUE if rule.enabled else MUTED))
            toggle = QPushButton("暂停" if rule.enabled else "启用")
            toggle.setAutoDefault(False)
            toggle.clicked.connect(lambda _, r=rule: self.apply_change(
                lambda: self.alerts.enable(r.id, not r.enabled)))
            layout.addWidget(toggle)
            delete = QPushButton("删除")
            delete.setAutoDefault(False)
            delete.clicked.connect(lambda _, r=rule: self.apply_change(lambda: self.alerts.remove(r.id)))
            layout.addWidget(delete)
            item = QListWidgetItem(self.rules)
            item.setSizeHint(row.sizeHint())
            self.rules.setItemWidget(item, row)
        self.reload_log()

    def reload_log(self):
        self.log.clear()
        events = self.alerts.history()
        if not events:
            self.log.addItem("    暂无触发记录，最多保留最近 100 条。")
        for title, body in events:
            item = QListWidgetItem(f"  {title}\n  {body}")
            item.setFont(font(13))
            self.log.addItem(item)
