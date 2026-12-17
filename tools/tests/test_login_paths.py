import os
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings, Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QPushButton
from tigeropen.tiger_open_config import TigerOpenClientConfig

from app_paths import AppPaths, KEY_ENV, KEY_NAME
from feed import TigerSource, check
from password import PasswordStore
from positions import ManualPositions, TigerPositions
from session import LoginDialog, login
from watchlist import WatchlistDB


class LoginPathTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "其他目录 #1"
        self.folder.mkdir()
        self.default = Path(tmp.name) / "default.sqlite3"
        self.enterContext(patch("app_paths.DATABASE", self.default))
        self.enterContext(patch.dict(os.environ))
        for key in list(os.environ):
            if key.startswith("TIGEROPEN_"):
                del os.environ[key]
        self.ini = str(Path(tmp.name) / "desktop.ini")
        self.key = self.folder / KEY_NAME
        self.key.write_text("tiger_id=offline\nprivate_key=placeholder\n")
        self.database = self.folder / "watchlist.sqlite3"
        self.secret = secrets.token_urlsafe(14)

    def settings(self):
        return QSettings(self.ini, QSettings.Format.IniFormat)

    def prepare_data(self):
        store = WatchlistDB(self.database)
        PasswordStore(store.db).save(self.secret, self.secret)
        store.add("US", "AMD", "AMD")
        ManualPositions(store.db).save("sample", "US", "AMD", "2", "4")
        store.close()

    def dialog(self):
        dialog = LoginDialog(self.settings())
        self.addCleanup(dialog.close)
        dialog.show()
        QTest.qWait(10)
        return dialog

    def test_browse_apply_login_and_reopen(self):
        self.prepare_data()
        d = self.dialog()
        self.assertEqual(d.mode, "setup")
        height = d.height()
        d.password.setText("discard this draft")
        d.settings_button.click()
        self.assertGreater(d.height(), height)
        self.assertFalse(d.submit.isEnabled())
        self.assertFalse(self.default.exists())
        with patch.object(QFileDialog, "getOpenFileName",
                          side_effect=[(str(self.key), ""), (str(self.database), "")]):
            for b in d.panel.findChildren(QPushButton):
                if b.text() == "浏览…":
                    b.click()
        self.assertEqual(d.panel.paths(), AppPaths(self.key, self.database))
        QTest.keyClick(d.panel.database, Qt.Key.Key_Return)
        self.assertTrue(d.isVisible())
        self.assertTrue(d.panel.isHidden())
        self.assertEqual(d.mode, "login")
        self.assertTrue(d.confirmation.isHidden())
        self.assertEqual(d.password.text(), "")
        self.assertTrue(d.password.hasFocus())
        self.assertIsNone(d.store)
        self.assertNotIn(KEY_ENV, os.environ)
        d.password.setText("wrong password")
        d.submit.click()
        self.assertTrue(d.message.isVisible())
        self.assertIsNone(d.store)
        d.password.setText(self.secret)
        d.submit.click()
        self.addCleanup(d.store.close)
        self.assertIn("AMD", d.store.stocks())
        self.assertEqual(len(ManualPositions(d.store.db).read()), 1)
        self.assertFalse(self.default.exists())
        saved = Path(self.ini).read_text()
        self.assertNotIn(self.secret, saved)
        self.assertNotIn("placeholder", saved)
        reopened = self.dialog()
        self.assertEqual(reopened.mode, "login")
        reopened.settings_button.click()
        self.assertEqual(reopened.panel.paths(), AppPaths(self.key, self.database))
        reopened.panel.database.clear()
        reopened.panel.cancel.click()
        self.assertEqual(reopened.mode, "login")
        reopened.settings_button.click()
        self.assertEqual(reopened.panel.database.text(), str(self.database))
        reopened.panel.database.clear()
        reopened.panel.apply.click()
        self.assertEqual(reopened.mode, "setup")
        self.assertTrue(reopened.confirmation.isVisible())
        self.assertFalse(self.default.exists())

    def test_directory_input_offline_sdk_and_demo_isolation(self):
        self.prepare_data()

        def choose_and_login():
            d = self.app.activeModalWidget()
            d.settings_button.click()
            d.panel.key.setText(str(self.folder))
            d.panel.database.setText(str(self.folder))
            d.panel.apply.click()
            d.password.setText(self.secret)
            d.submit.click()

        QTimer.singleShot(0, choose_and_login)
        store = login(self.settings(), demo=True)
        self.assertNotIn(KEY_ENV, os.environ)
        self.assertEqual(ManualPositions(store.db).read(), [])
        store.close()
        QTimer.singleShot(0, choose_and_login)
        store = login(self.settings())
        self.assertEqual(len(ManualPositions(store.db).read()), 1)
        store.close()
        self.assertEqual(os.environ[KEY_ENV], str(self.key))
        with patch("tigeropen.tiger_open_config.TigerOpenClientConfig",
                   side_effect=lambda **kw: TigerOpenClientConfig(enable_dynamic_domain=False, **kw)), \
             patch("tigeropen.quote.quote_client.QuoteClient"), \
             patch("tigeropen.trade.trade_client.TradeClient") as trade:
            self.assertEqual(TigerSource().config.tiger_id, "offline")
            trade.return_value.get_managed_accounts.return_value = []
            with self.assertRaises(ValueError):
                TigerPositions.clients_for(False)
            self.assertEqual(trade.call_args.args[0].tiger_id, "offline")

    def test_bad_selections_and_missing_saved_file_are_recoverable(self):
        other = self.folder / "other.db"
        db = sqlite3.connect(other)
        db.execute("CREATE TABLE unrelated(id)")
        db.close()
        before = other.read_bytes(), other.stat().st_mode
        d = self.dialog()
        d.settings_button.click()
        for key, data in [(self.folder / "absent.properties", self.database),
                          (self.key, self.database), (self.key, other), (self.key, self.key)]:
            d.panel.key.setText(str(key))
            d.panel.database.setText(str(data))
            d.panel.apply.click()
            self.assertTrue(d.panel.error.isVisible())
            self.assertFalse(d.submit.isEnabled())
            self.assertEqual(AppPaths.load(self.settings()), AppPaths())
        self.assertEqual(before, (other.read_bytes(), other.stat().st_mode))
        self.assertFalse(self.database.exists())
        QTest.keyClick(d.panel.key, Qt.Key.Key_Escape)
        self.assertTrue(d.isVisible())
        self.assertFalse(d.panel.isVisible())
        AppPaths(self.key, self.database).save(self.settings())
        stale = self.dialog()
        self.assertTrue(stale.panel.error.isVisible())
        self.assertFalse(stale.submit.isEnabled())
        self.assertFalse(self.database.exists())
        WatchlistDB(self.database).close()
        stale.panel.apply.click()
        self.assertEqual(stale.mode, "setup")
        self.database.rename(self.folder / "moved.sqlite3")
        stale.submit.click()
        self.assertTrue(stale.panel.error.isVisible())
        self.assertFalse(self.database.exists())

    def test_terminal_check_uses_chosen_database_and_key_only_after_login(self):
        self.prepare_data()
        paths = AppPaths(self.key, self.database)
        paths.save(self.settings())
        with patch("password.terminal_login", side_effect=[False, True]) as authenticate, \
             patch("feed.TigerSource") as tiger, patch("builtins.print"):
            self.assertEqual(check(AppPaths.load(self.settings())), 1)
            tiger.assert_not_called()
            self.assertNotIn(KEY_ENV, os.environ)
            tiger.return_value.snapshot.return_value = ([], "")
            check(AppPaths.load(self.settings()))
            self.assertEqual(authenticate.call_count, 2)
            self.assertIn("AMD", tiger.return_value.snapshot.call_args.kwargs["symbols"])
            self.assertEqual(os.environ[KEY_ENV], str(self.key))
            self.assertFalse(self.default.exists())
