"""Market-specific lookup with an offline manual-entry fallback."""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup, QDialog, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout,
)

from market import MARKETS
from style import BLUE, INK, MUTED, font
from watchlist import normalize
from widgets import label


class StockDialog(QDialog):
    requested = pyqtSignal(str)

    def __init__(self, parent, market, stocks, catalogs):
        super().__init__(parent)
        self.stocks = stocks
        self.catalogs = catalogs
        self.market = market
        self.setWindowTitle("添加自选")
        self.setFixedSize(458, 438)
        self.setStyleSheet(f"""
            QDialog {{background: white;}}
            QPushButton {{border: 1px solid #d9e2ef; border-radius: 7px; padding: 7px 14px;
                          background: white; color: {INK};}}
            QPushButton:hover {{background: #edf4ff;}}
            QPushButton:checked, #save {{background: {BLUE}; color: white; border-color: {BLUE};}}
            QPushButton#save:disabled {{background: #c6d1e3; border-color: #c6d1e3;}}
            QLineEdit, QListWidget {{border: 1px solid #d9e2ef; border-radius: 7px;
                                   color: {INK}; padding: 6px; background: white;}}
            QLineEdit:focus {{border-color: {BLUE};}}
            QListWidget::item {{height: 33px; padding-left: 7px; border-radius: 5px;}}
            QListWidget::item:selected {{background: #eaf1ff; color: {BLUE};}}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        layout.addWidget(label("添加自选股票", 19, bold=True))
        tabs = QHBoxLayout()
        self.markets = QButtonGroup(self)
        for key, info in MARKETS.items():
            button = QPushButton(info.label)
            button.setCheckable(True)
            button.setChecked(key == market)
            button.clicked.connect(lambda _, m=key: self.switch(m))
            button.setAutoDefault(False)
            self.markets.addButton(button)
            tabs.addWidget(button)
        layout.addLayout(tabs)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(60)
        self.search.setFixedHeight(38)
        self.search.textChanged.connect(self.results)
        layout.addWidget(self.search)
        self.matches = QListWidget()
        self.matches.currentItemChanged.connect(self.check_choice)
        self.matches.itemDoubleClicked.connect(lambda _: self.submit())
        layout.addWidget(self.matches, 1)
        self.hint = label("", 12, MUTED)
        layout.addWidget(self.hint)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = QPushButton("取消")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.save = QPushButton("加入自选")
        self.save.setObjectName("save")
        self.save.setFont(font(14, True))
        self.save.setDefault(True)
        self.save.clicked.connect(self.submit)
        actions.addWidget(self.save)
        layout.addLayout(actions)

    def switch(self, market):
        self.market = market
        self.search.clear()
        example = {"US": "AMD 或 美国超微", "HK": "00700 或 腾讯", "CN": "600519 或 贵州茅台"}
        self.search.setPlaceholderText("输入代码或名称，如 " + example[market])
        self.search.setFocus()
        self.results()
        if market not in self.catalogs:
            self.requested.emit(market)

    def results(self):
        query = self.search.text().strip().upper()
        names = self.catalogs.get(self.market)
        self.matches.clear()
        self.save.setEnabled(False)
        if not query:
            if names is None:
                self.hint.setText("正在载入股票名称，也可以直接输入代码")
            elif not names:
                self.hint.setText("可直接输入代码添加")
            else:
                self.hint.setText(f"可搜索 {len(names):,} 只{MARKETS[self.market].label}股票及 ETF")
            return
        try:
            code = normalize(self.market, query)
        except ValueError:
            code = None

        candidates = []
        if names:
            if code in names:
                candidates.append(code)
            for symbol, name in names.items():
                if symbol != code and symbol.startswith(query):
                    candidates.append(symbol)
                if len(candidates) >= 30:
                    break
            if len(candidates) < 30:
                for symbol, name in names.items():
                    if query in name.upper() and symbol not in candidates:
                        candidates.append(symbol)
                    if len(candidates) >= 30:
                        break
        elif code:
            candidates.append(code)

        for symbol in candidates:
            name = (names or {}).get(symbol, "")
            prefix = "已添加   " if symbol in self.stocks else ""
            item = QListWidgetItem(f"{prefix}{symbol}    {name}")
            item.setData(Qt.ItemDataRole.UserRole, (symbol, name))
            item.setToolTip(item.text())
            self.matches.addItem(item)
        if not candidates:
            self.hint.setText("未找到匹配的股票，请检查市场和代码" if names else "请填写有效的股票代码")
        else:
            self.matches.setCurrentRow(0)

    def check_choice(self, item):
        if item is None:
            self.save.setEnabled(False)
            return
        self.symbol, self.name = item.data(Qt.ItemDataRole.UserRole)
        duplicate = self.symbol in self.stocks
        self.hint.setText(f"{self.symbol} 已在自选中" if duplicate else
                          f"将添加到{MARKETS[self.market].label}自选 · {self.symbol}")
        self.save.setEnabled(not duplicate)

    def submit(self):
        if self.save.isEnabled() and self.matches.currentItem():
            self.accept()
