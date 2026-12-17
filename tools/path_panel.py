"""Collapsible file selectors on the startup login form."""
import os
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout

from app_paths import AppPaths, KEY_ENV, KEY_NAME, file_path
from style import BORDER, INK, MUTED, font
from watchlist import DATABASE
from widgets import label


class PathPanel(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("paths")
        self.setStyleSheet(f"""
            #paths {{border-top: 1px solid {BORDER};}}
            QLineEdit {{padding: 0 8px;}}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 14, 0, 0)
        layout.setSpacing(7)

        def button(text, width):
            control = QPushButton(text)
            control.setAutoDefault(False)
            control.setFixedSize(width, 34)
            control.setFont(font(13, True))
            control.setCursor(Qt.CursorShape.PointingHandCursor)
            return control

        def row(title, placeholder, filters):
            field = QLineEdit()
            field.setFixedHeight(36)
            field.setFont(font(13))
            field.setAccessibleName(title)
            field.setPlaceholderText(placeholder)
            field.setClearButtonEnabled(True)
            field.textChanged.connect(field.setToolTip)
            layout.addWidget(label(title, 13, INK, True))
            line = QHBoxLayout()
            line.addWidget(field, 1)
            browse = button("浏览…", 66)
            browse.setAccessibleName("选择" + title)
            browse.clicked.connect(lambda: self.browse(field, title, filters))
            line.addWidget(browse)
            layout.addLayout(line)
            return field

        self.key = row("老虎 Key 配置文件", KEY_NAME, "老虎配置文件 (*.properties)")
        self.database = row("自选数据库", DATABASE.name, "SQLite 数据库 (*.sqlite3 *.sqlite *.db)")
        self.error = label("", 12, "#b53744")
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addWidget(label("留空使用默认位置", 12, MUTED))
        actions.addStretch()
        self.cancel = button("取消", 66)
        self.apply = button("确定", 82)
        self.apply.setObjectName("applyPaths")
        actions.addWidget(self.cancel)
        actions.addWidget(self.apply)
        layout.addSpacing(3)
        layout.addLayout(actions)

    def populate(self, paths):
        self.error.hide()
        self.key.setText(str(paths.key or os.getenv(KEY_ENV, "")))
        self.database.setText(str(paths.database or ""))

    def browse(self, field, title, filters):
        start = field.text().strip()
        if not start:
            other = self.database if field is self.key else self.key
            start = other.text().strip()
            if start and not Path(start).is_dir():
                start = str(Path(start).parent)
        if not start:
            # Offer the original standalone installation as a starting folder only.
            previous = Path.home() / "Documents" / "tiger_key"
            start = str(previous if previous.is_dir() else Path.home())
        selected, _ = QFileDialog.getOpenFileName(
            self, "选择" + title, os.path.expanduser(start),
            filters + ";;所有文件 (*)")
        if selected:
            field.setText(selected)

    def paths(self):
        return AppPaths(file_path(self.key.text(), KEY_NAME),
                        file_path(self.database.text(), DATABASE.name))
