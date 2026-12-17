import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings, QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox

from feed import Feed, check
from gui import Window
from password import PasswordError, PasswordStore, terminal_login
from session import IDLE_SECONDS, PasswordDialog, login
from style import font
from watchlist import WatchlistDB


class PasswordTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "temp.sqlite3"
        self.store = WatchlistDB(self.path)
        self.addCleanup(self.store.close)
        self.passwords = PasswordStore(self.store.db)
        self.secret = secrets.token_urlsafe(20)

    def test_salted_verifier_reopen_change_and_setup_race(self):
        db, secret = self.passwords, self.secret
        self.assertFalse(db.configured())
        for invalid in ("", " "*12, "short"):
            with self.assertRaises(PasswordError):
                db.save(invalid, invalid)
        with self.assertRaises(PasswordError):
            db.save(secret, secret + "x")
        db.save(secret, secret)
        row = self.store.db.execute("SELECT salt,digest FROM app_login").fetchone()
        self.assertEqual(tuple(map(len, row)), (16, 32))
        self.assertNotIn(secret.encode(), self.path.read_bytes())
        other = WatchlistDB(self.path, demo=True)
        self.addCleanup(other.close)
        second = PasswordStore(other.db)
        self.assertTrue(second.configured())
        second.verify(secret)
        with self.assertRaises(PasswordError):
            second.save(secret + "X", secret + "X")
        with self.assertRaises(PasswordError):
            second.save(secret, secret, current="bad")
        db.save(secret, secret, current=secret)
        updated = self.store.db.execute("SELECT salt,digest FROM app_login").fetchone()
        self.assertNotEqual(updated[0], row[0])
        self.assertNotEqual(updated[1], row[1])
        new = "安全验证 " + secret
        second.save(new, new, current=secret)
        db.verify(new)
        with self.assertRaises(PasswordError):
            db.verify(secret)
        self.assertNotIn(new.encode(), self.path.read_bytes())

    def test_missing_or_invalid_record_cannot_restart_setup(self):
        self.passwords.save(self.secret, self.secret)
        with self.store.db:
            self.store.db.execute("UPDATE app_login SET scheme='unrecognized'")
        with self.assertRaises(PasswordError):
            self.passwords.verify(self.secret)
        with self.store.db:
            self.store.db.execute("DELETE FROM app_login")
        with self.assertRaises(PasswordError):
            self.passwords.configured()
        with self.assertRaises(PasswordError):
            self.passwords.save(self.secret, self.secret)

    def test_check_requires_login_before_accessing_watchlist_or_tiger(self):
        with patch('feed.WatchlistDB', return_value=self.store), patch.object(self.store, "stocks") as stocks, \
             patch('feed.TigerSource') as tiger, patch("builtins.print"):
            self.assertEqual(check(), 1)
            stocks.assert_not_called()
            tiger.assert_not_called()

    def test_check_terminal_password(self):
        self.passwords.save(self.secret, self.secret)
        with patch("password.sys.stdin.isatty", return_value=True), patch("builtins.print"), \
             patch("password.getpass", side_effect=["wrong", self.secret]):
            self.assertFalse(terminal_login(self.store.db))
            self.assertTrue(terminal_login(self.store.db))


class SessionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setFont(font(14))

    def setUp(self):
        self.secret = secrets.token_urlsafe(18)
        self.store = WatchlistDB(":memory:")
        self.addCleanup(self.store.close)

    def open_window(self):
        PasswordStore(self.store.db).save(self.secret, self.secret)
        w = Window(Feed(demo=True), self.store)
        self.addCleanup(w.close)
        w.show()
        QTest.qWait(20)
        self.now = Mock(return_value=0)
        w.session.clock = self.now
        w.session.deadline = IDLE_SECONDS
        return w

    def test_setup_and_login_dialog(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = QSettings(str(Path(directory.name) / "desktop.ini"), QSettings.Format.IniFormat)
        modes = []

        def setup():
            dialog = self.app.activeModalWidget()
            modes.append(dialog.mode)
            dialog.password.setText(self.secret)
            dialog.confirmation.setText(self.secret)
            dialog.submit.click()

        with patch("app_paths.DATABASE", Path(directory.name) / "watchlist.sqlite3"):
            QTimer.singleShot(0, setup)
            store = login(settings)
            self.assertIsNotNone(store)
            self.addCleanup(store.close)
            QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
            self.assertIsNone(login(settings))
        self.assertEqual(modes, ["setup"])
        d = PasswordDialog(PasswordStore(store.db), "login")
        d.show()
        self.assertEqual(d.password.echoMode(), QLineEdit.EchoMode.Password)
        d.password.setText("incorrect")
        d.submit.click()
        self.assertTrue(d.isVisible())
        self.assertEqual(d.password.text(), "")
        d.password.setText(self.secret)
        QTest.keyClick(d.password, Qt.Key.Key_Return)
        self.assertEqual(d.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(d.password.text(), "")

    def test_five_minute_deadline_resets_only_for_input(self):
        w = self.open_window()
        s = w.session
        self.assertEqual(IDLE_SECONDS, 300)
        self.now.return_value = 299.9
        w.update_status()
        w.consume()
        w.update_plot()
        s.check()
        self.assertFalse(s.locked)
        self.assertEqual(s.deadline, 300)
        QTest.mouseClick(w.listing.rows["MSFT"], Qt.MouseButton.LeftButton)
        self.assertEqual(s.deadline, 599.9)
        w.listing.add.click()
        self.now.return_value = 500
        QTest.keyClicks(w.dialog.search, "A")
        self.assertEqual(s.deadline, 800)
        self.now.return_value = 799.95
        s.check()
        self.assertFalse(s.locked)
        self.now.return_value = 800
        QTest.qWait(120)
        self.assertTrue(s.locked)
        self.assertFalse(w.isVisible())
        self.assertFalse(w.dialog.isVisible())
        self.assertTrue(s.unlock_dialog.isVisible())
        s.unlock_dialog.password.setText("incorrect")
        s.unlock_dialog.accept()
        self.assertTrue(s.locked)
        self.assertFalse(w.isVisible())
        self.now.return_value = 850
        s.unlock_dialog.password.setText(self.secret)
        s.unlock_dialog.accept()
        self.assertFalse(s.locked)
        self.assertTrue(w.isVisible())
        self.assertEqual(w.symbol, "MSFT")
        self.assertTrue(w.dialog.isVisible())
        self.assertEqual(w.dialog.search.text(), "A")
        self.assertEqual(s.deadline, 1150)
        w.dialog.reject()

    def test_resume_after_suspension_and_private_notifications(self):
        w = self.open_window()
        self.now.return_value = 301
        QTest.mouseClick(w.pages.button(1), Qt.MouseButton.LeftButton)
        self.assertTrue(w.session.locked)
        self.assertFalse(w.in_portfolio)
        with patch("gui.shutil.which", return_value="/bin/notify-send"), \
             patch("gui.QProcess.startDetached") as notify:
            w.notify_alert("secret ticker", "secret price")
            self.assertNotIn("secret", str(notify.call_args))
            self.assertTrue(w.banner.isHidden())
            self.assertEqual(w.unread, 1)
        with patch.object(QApplication, "quit") as quit_app:
            w.session.unlock_dialog.reject()
            quit_app.assert_called_once()
        self.assertFalse(w.isVisible())

    def test_change_and_manual_lock_preserve_portfolio_draft(self):
        w = self.open_window()
        s = w.session
        s.change_password()
        d = s.change_dialog
        new = secrets.token_urlsafe(20)
        d.current.setText(self.secret)
        d.password.setText(new)
        d.confirmation.setText(new)
        d.submit.click()
        self.assertIsNone(s.change_dialog)
        w.pages.button(1).click()
        w.portfolio.add.click()
        w.portfolio.dialog.platform.setEditText("private draft")
        QTest.keyClick(w.portfolio.dialog.platform.lineEdit(), Qt.Key.Key_L, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(s.locked)
        self.assertFalse(w.portfolio.dialog.isVisible())
        s.unlock_dialog.password.setText(self.secret)
        s.unlock_dialog.accept()
        self.assertTrue(s.locked)
        s.unlock_dialog.password.setText(new)
        s.unlock_dialog.accept()
        self.assertEqual(w.portfolio.dialog.platform.currentText(), "private draft")
        self.assertTrue(w.portfolio.dialog.isVisible())
        w.portfolio.dialog.reject()
        w.lock_button.click()
        self.assertTrue(s.locked)

    def test_lock_cancels_confirmation_and_password_edit(self):
        w = self.open_window()
        QTimer.singleShot(40, w.session.lock)
        QTimer.singleShot(1000, lambda: [m.reject() for m in w.findChildren(QMessageBox)])
        w.remove_stock("MSFT")
        self.assertIn("MSFT", w.store.stocks())
        self.assertTrue(w.session.locked)
        w.session.unlock_dialog.password.setText(self.secret)
        w.session.unlock_dialog.accept()
        w.session.change_password()
        w.session.change_dialog.current.setText(self.secret)
        w.session.lock()
        self.assertIsNone(w.session.change_dialog)
