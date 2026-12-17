"""Password forms and an application-wide inactivity timer for the desktop app."""
import math
import sqlite3
import time

from PyQt6.QtCore import QByteArray, QEvent, QObject, Qt, QTimer
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
    QPushButton, QToolButton, QToolTip, QVBoxLayout,
)

from app_paths import AppPaths
from password import PasswordError, PasswordStore
from path_panel import PathPanel
from style import BLUE, INK, MUTED, font, glyph
from watchlist import WatchlistDB, has_login
from widgets import label


IDLE_SECONDS = 5 * 60


def restore_geometry(settings, name, widget):
    if settings is None:
        return
    saved = settings.value(f"geometry/{name}")
    # Qt also checks whether the saved screen and window bounds are still usable.
    if not isinstance(saved, QByteArray) or not saved:
        return
    widget.restoreGeometry(saved)
    if isinstance(widget, QDialog):
        # Setup, login and unlock have different numbers of fields.
        widget.adjustSize()
    # Window managers add the title bar and frame after the initial placement.
    QTimer.singleShot(0, lambda: fit_screen(widget))


def fit_screen(widget):
    if not widget.isVisible() or widget.isMaximized() or widget.isMinimized() or widget.isFullScreen():
        return
    area = widget.screen().availableGeometry()
    frame = widget.frameGeometry()
    if area.contains(frame):
        return
    excess = frame.size() - area.size()
    widget.resize(widget.width() - max(0, excess.width()), widget.height() - max(0, excess.height()))
    frame = widget.frameGeometry()
    x = max(area.left(), min(frame.left(), area.right() - frame.width() + 1))
    y = max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1))
    widget.move(x, y)


def save_geometry(settings, name, widget):
    if settings is not None:
        settings.setValue(f"geometry/{name}", widget.saveGeometry())
        settings.sync()


def elapsed_clock():
    # Linux CLOCK_BOOTTIME includes time spent suspended, unlike CLOCK_MONOTONIC.
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


class PasswordDialog(QDialog):
    def __init__(self, passwords, mode, parent=None):
        super().__init__(parent)
        self.passwords = passwords
        self.setWindowIcon(QIcon(glyph("app", 48)))
        self.setFixedWidth(422)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setStyleSheet(f"""
            QDialog {{background: white;}}
            QLineEdit {{border: 1px solid #ced9eb; border-radius: 8px; padding: 0 12px;
                        background: #f8faff; color: {INK}; selection-background-color: {BLUE};}}
            QLineEdit:focus {{border: 1px solid {BLUE}; background: white;}}
            QPushButton {{border-radius: 8px; background: #edf3ff; color: {BLUE}; border: none;}}
            QPushButton:hover {{background: #dfeafe;}}
            #submit, #applyPaths {{background: {BLUE}; color: white;}}
            #submit:hover, #applyPaths:hover {{background: #174fc9;}}
            #submit:disabled {{background: #e2e8f2; color: {MUTED};}}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 29, 32, 26)
        layout.setSpacing(10)
        brand = self.brand = QHBoxLayout()
        brand.setSpacing(10)
        icon = QLabel()
        icon.setPixmap(glyph("app", 35))
        brand.addWidget(icon)
        brand.addWidget(label("自选行情", 18, INK, True))
        brand.addStretch()
        if mode in ("change", "unlock"):
            brand.addWidget(label("本机登录", 12, MUTED))
        layout.addLayout(brand)
        layout.addSpacing(10)
        self.title = label("", 24, INK, True)
        self.hint = label("", 13, MUTED)
        layout.addWidget(self.title)
        layout.addWidget(self.hint)
        layout.addSpacing(5)
        self.fields = []

        def entry(name):
            field = QLineEdit()
            field.setPlaceholderText(name)
            field.setAccessibleName(name)
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setInputMethodHints(Qt.InputMethodHint.ImhHiddenText |
                                      Qt.InputMethodHint.ImhNoPredictiveText |
                                      Qt.InputMethodHint.ImhSensitiveData)
            field.setFixedHeight(43)
            self.fields.append(field)
            layout.addWidget(field)
            return field

        self.current = entry("当前密码") if mode == "change" else None
        self.password = entry("登录密码")
        self.confirmation = entry("再次输入新密码") if mode != "unlock" else None
        self.message = label("", 13, "#b53744")
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.hide()
        layout.addWidget(self.message)
        self.note = label("", 12, MUTED)
        layout.addWidget(self.note)
        layout.addSpacing(6)
        actions = QHBoxLayout()
        self.cancel = QPushButton("取消" if mode == "change" else "退出程序")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.reject)
        self.submit = QPushButton()
        self.submit.setObjectName("submit")
        self.submit.setDefault(True)
        self.submit.clicked.connect(self.accept)
        for button, weight in ((self.cancel, 1), (self.submit, 2)):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedHeight(41)
            button.setFont(font(14, True))
            actions.addWidget(button, weight)
        layout.addLayout(actions)
        self.set_mode(mode)

    def set_mode(self, mode):
        self.mode = mode
        title, hint, action = {
            "setup": ("设置登录密码", "首次使用，请设置至少 8 个字符的本机密码。", "设置并登录"),
            "login": ("登录", "请输入本机登录密码，继续查看行情和持仓。", "登录"),
            "unlock": ("已锁定", "请输入本机登录密码，继续上次的操作。", "解锁"),
            "change": ("修改登录密码", "验证当前密码后，设置至少 8 个字符的新密码。", "保存新密码"),
        }[mode]
        self.setWindowTitle("自选行情  ·  " + title)
        self.title.setText(title)
        self.hint.setText(hint)
        self.submit.setText(action)
        changing = mode in ("setup", "change")
        self.note.setText("请妥善保管密码，程序无法找回原密码。" if changing else "连续 5 分钟未操作将自动锁定。")
        self.password.setPlaceholderText("新密码" if changing else "登录密码")
        self.password.setAccessibleName(self.password.placeholderText())
        if self.confirmation is not None:
            self.confirmation.setVisible(changing)
        self.message.hide()
        for field in self.fields:
            field.clear()
        self.fields[0].setFocus()
        self.adjustSize()

    def accept(self):
        try:
            if self.mode in ("login", "unlock"):
                self.passwords.verify(self.password.text())
            else:
                self.passwords.save(self.password.text(), self.confirmation.text(),
                                    current=self.current.text() if self.current else None)
        except (PasswordError, sqlite3.Error) as exc:
            self.message.setText(str(exc) if isinstance(exc, PasswordError)
                                 else "无法访问登录信息，请检查本机数据库。")
            self.message.show()
            for field in self.fields:
                field.clear()
            self.fields[0].setFocus()
            self.adjustSize()
            return
        super().accept()

    def done(self, result):
        for field in self.fields:
            field.clear()
        super().done(result)


class LoginDialog(PasswordDialog):
    """Select the files before authenticating against the chosen database."""
    def __init__(self, settings, *, demo=False):
        super().__init__(None, "login")
        self.settings = settings
        self.demo = demo
        self.store = None
        self.existing = None
        self.paths = AppPaths.load(settings)
        self.settings_button = QPushButton("设置")
        self.settings_button.setCheckable(True)
        self.settings_button.setAutoDefault(False)
        self.settings_button.setFixedSize(64, 32)
        self.settings_button.setFont(font(13, True))
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.brand.addWidget(self.settings_button)
        self.panel = PathPanel()
        self.panel.hide()
        self.layout().addWidget(self.panel)
        self.settings_button.toggled.connect(self.toggle_settings)
        self.panel.apply.clicked.connect(self.apply_settings)
        self.panel.cancel.clicked.connect(self.settings_button.click)
        self.configure(self.paths)

    def configure(self, paths, *, save=False):
        try:
            if not self.demo or paths.key != self.paths.key:
                paths.validate_key()
            existing = paths.database is not None or paths.data_file.exists()
            configured = existing and has_login(paths.data_file)
            if save:
                paths.save(self.settings)
        except (OSError, ValueError, sqlite3.Error) as exc:
            self.path_error(str(exc) if isinstance(exc, ValueError)
                            else "无法读取自选数据库，请检查文件格式和访问权限。")
            return
        self.paths = paths
        self.existing = existing
        self.set_mode("login" if configured else "setup")
        self.settings_button.setChecked(False)
        self.submit.setEnabled(True)
        self.password.setFocus()
        self.adjustSize()
        fit_screen(self)

    def path_error(self, message):
        self.settings_button.setChecked(True)
        self.panel.error.setText(message)
        self.panel.error.show()
        self.adjustSize()
        fit_screen(self)

    def toggle_settings(self, opened):
        if opened:
            self.panel.populate(self.paths)
            self.message.hide()
        self.panel.setVisible(opened)
        self.submit.setEnabled(not opened and self.existing is not None)
        self.panel.apply.setDefault(opened)
        self.submit.setDefault(not opened)
        self.settings_button.setText("收起" if opened else "设置")
        (self.panel.key if opened else self.password).setFocus()
        self.adjustSize()
        fit_screen(self)

    def apply_settings(self):
        try:
            paths = self.panel.paths()
        except ValueError as exc:
            self.path_error(str(exc))
            return
        self.configure(paths, save=True)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.settings_button.isChecked():
            self.settings_button.setChecked(False)
            return
        super().keyPressEvent(event)

    def accept(self):
        if not self.submit.isEnabled():
            return
        try:
            if not self.demo:
                self.paths.validate_key()
            store = WatchlistDB(self.paths.data_file, demo=self.demo, existing=self.existing)
        except ValueError as exc:
            self.path_error(str(exc))
            return
        except (OSError, sqlite3.Error):
            self.path_error("无法打开自选数据库，请检查文件和读写权限。")
            return
        self.existing = True
        self.passwords = PasswordStore(store.db)
        super().accept()
        if self.result() == QDialog.DialogCode.Accepted:
            self.store = store
        else:
            store.close()


def login(settings, *, demo=False):
    dialog = LoginDialog(settings, demo=demo)
    restore_geometry(settings, "login", dialog)
    dialog.exec()
    save_geometry(settings, "login", dialog)
    if dialog.store is not None and not demo:
        dialog.paths.use_key()
    return dialog.store


class SessionGuard(QObject):
    INPUT = {
        QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.ShortcutOverride,
        QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick,
        QEvent.Type.MouseMove, QEvent.Type.Wheel, QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate,
        QEvent.Type.TouchEnd, QEvent.Type.TabletPress, QEvent.Type.TabletMove, QEvent.Type.TabletRelease,
        QEvent.Type.NativeGesture, QEvent.Type.InputMethod,
    }

    def __init__(self, window, clock=elapsed_clock):
        super().__init__(window)
        self.window = window
        self.passwords = PasswordStore(window.store.db)
        self.clock = clock
        self.deadline = clock() + IDLE_SECONDS
        self.locked = False
        self.unlock_dialog = None
        self.change_dialog = None
        self.paused = []
        self.pointer = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.check)
        self.timer.start(1000)
        QApplication.instance().installEventFilter(self)

    def control(self):
        button = QToolButton(self.window)
        button.setText("锁定")
        button.setFont(font(13, True))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFixedSize(70, 34)
        button.setToolTip("立即锁定 (Ctrl+L) · 右侧菜单可修改登录密码")
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setStyleSheet("""
            QToolButton {background: #263955; border: 1px solid #3a4d69; border-radius: 7px;
                         color: white; padding-right: 12px;}
            QToolButton:hover {background: #38506e;}
            QToolButton::menu-button {width: 20px; border-left: 1px solid #455876;}
        """)
        menu = QMenu(button)
        menu.addAction("立即锁定    Ctrl+L", self.lock)
        menu.addAction("修改登录密码…", self.change_password)
        button.setMenu(menu)
        button.clicked.connect(self.lock)
        return button

    def eventFilter(self, obj, event):
        kind = event.type()
        if self.locked:
            return False
        if kind in self.INPUT:
            now = self.clock()
            manual = (kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_L
                      and event.modifiers() == Qt.KeyboardModifier.ControlModifier)
            if manual or now >= self.deadline:
                # A delayed timer (e.g. after sleep) must not let the first click renew the session.
                self.lock()
                return True
            if kind == QEvent.Type.MouseMove:
                point = event.globalPosition()
                if self.pointer == point:
                    return False
                self.pointer = point
            self.deadline = now + IDLE_SECONDS
        elif kind == QEvent.Type.ApplicationStateChange:
            self.check()
        return False

    def check(self):
        if self.locked:
            return
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            self.lock()
        else:
            self.timer.start(min(1000, math.ceil(remaining * 1000)))

    def change_password(self):
        if self.locked or self.change_dialog:
            return
        dialog = self.change_dialog = PasswordDialog(self.passwords, "change", self.window)
        dialog.finished.connect(lambda: setattr(self, "change_dialog", None))
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()

    def lock(self):
        if self.locked:
            return
        self.locked = True
        self.timer.stop()
        window = self.window
        minimized = window.isMinimized()
        active = QApplication.applicationState() == Qt.ApplicationState.ApplicationActive
        window.listing.drag.cancel()
        window.banner.hide()
        window.dismiss.stop()
        QToolTip.hideText()
        popup = QApplication.activePopupWidget()
        if popup:
            popup.close()
        if self.change_dialog:
            self.change_dialog.reject()
        # Cancel pending confirmations. Keep ordinary editors and unsaved drafts hidden.
        for dialog in window.findChildren(QDialog):
            if dialog.isVisible():
                if isinstance(dialog, QMessageBox):
                    dialog.reject()
                else:
                    dialog.hide()
                    self.paused.append(dialog)
        # Preserve the main window before it is hidden, even if the user quits while locked.
        save_geometry(window.settings, "main", window)
        window.hide()
        dialog = self.unlock_dialog = PasswordDialog(self.passwords, "unlock")
        restore_geometry(window.settings, "login", dialog)
        dialog.finished.connect(self.finish_unlock)
        dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not active)
        if minimized:
            dialog.showMinimized()
        else:
            dialog.show()

    def finish_unlock(self, result):
        save_geometry(self.window.settings, "login", self.unlock_dialog)
        self.unlock_dialog.deleteLater()
        self.unlock_dialog = None
        if result != QDialog.DialogCode.Accepted:
            self.window.close()
            QApplication.quit()
            return
        self.deadline = self.clock() + IDLE_SECONDS
        self.locked = False
        self.timer.start(1000)
        window = self.window
        window.show()
        if window.isMinimized():
            window.showNormal()
        for dialog in self.paused:
            dialog.show()
        self.paused.clear()

    def stop(self):
        self.timer.stop()
        QApplication.instance().removeEventFilter(self)
        if self.unlock_dialog:
            self.unlock_dialog.hide()
            self.unlock_dialog.deleteLater()
            self.unlock_dialog = None
