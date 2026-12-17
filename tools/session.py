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

from password import PasswordError, PasswordStore
from style import BLUE, INK, MUTED, font, glyph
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
        self.mode = mode
        title, hint, action = {
            "setup": ("设置登录密码", "首次使用，请设置至少 8 个字符的本机密码。", "设置并登录"),
            "login": ("登录", "请输入本机登录密码，继续查看行情和持仓。", "登录"),
            "unlock": ("已锁定", "请输入本机登录密码，继续上次的操作。", "解锁"),
            "change": ("修改登录密码", "验证当前密码后，设置至少 8 个字符的新密码。", "保存新密码"),
        }[mode]
        self.setWindowTitle("自选行情  ·  " + title)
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
            #submit {{background: {BLUE}; color: white;}}
            #submit:hover {{background: #174fc9;}}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 29, 32, 26)
        layout.setSpacing(10)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        icon = QLabel()
        icon.setPixmap(glyph("app", 35))
        brand.addWidget(icon)
        brand.addWidget(label("自选行情", 18, INK, True))
        brand.addStretch()
        brand.addWidget(label("本机登录", 12, MUTED))
        layout.addLayout(brand)
        layout.addSpacing(10)
        layout.addWidget(label(title, 24, INK, True))
        layout.addWidget(label(hint, 13, MUTED))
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
        changing = mode in ("setup", "change")
        self.password = entry("新密码" if changing else "登录密码")
        self.confirmation = entry("再次输入新密码") if changing else None
        self.message = label("", 13, "#b53744")
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.hide()
        layout.addWidget(self.message)
        note = "请妥善保管密码，程序无法找回原密码。" if changing else "连续 5 分钟未操作将自动锁定。"
        layout.addWidget(label(note, 12, MUTED))
        layout.addSpacing(6)
        actions = QHBoxLayout()
        self.cancel = QPushButton("取消" if mode == "change" else "退出程序")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.reject)
        self.submit = QPushButton(action)
        self.submit.setObjectName("submit")
        self.submit.setDefault(True)
        self.submit.clicked.connect(self.accept)
        for button, weight in ((self.cancel, 1), (self.submit, 2)):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedHeight(41)
            button.setFont(font(14, True))
            actions.addWidget(button, weight)
        layout.addLayout(actions)
        self.fields[0].setFocus()
        self.adjustSize()

    def accept(self):
        try:
            if self.confirmation is None:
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


def login(db, settings=None):
    passwords = PasswordStore(db)
    mode = "login" if passwords.configured() else "setup"
    dialog = PasswordDialog(passwords, mode)
    restore_geometry(settings, "login", dialog)
    result = dialog.exec()
    save_geometry(settings, "login", dialog)
    return result == QDialog.DialogCode.Accepted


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
