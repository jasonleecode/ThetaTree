import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QByteArray, QPoint, QSettings, QSize, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

from feed import Feed
from gui import Window
from session import login, restore_geometry, save_geometry
from style import font
from watchlist import WatchlistDB


class LayoutTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setFont(font(14))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "desktop.ini")

    def settings(self):
        return QSettings(self.path, QSettings.Format.IniFormat)

    def main_window(self):
        window = Window(Feed(demo=True), settings=self.settings())
        self.addCleanup(window.close)
        window.show()
        QTest.qWait(25)
        return window

    def test_main_maximize_minimize_and_invalid_settings(self):
        self.settings().setValue("geometry/main", QByteArray(b"invalid"))
        window = self.main_window()
        self.assertFalse(window.isMaximized())
        window.showMaximized()
        QTest.qWait(15)
        window.close()
        reopened = self.main_window()
        self.assertTrue(reopened.isMaximized())
        reopened.showNormal()
        reopened.showMinimized()
        QTest.qWait(15)
        reopened.close()
        restored = self.main_window()
        self.assertFalse(restored.isMinimized())

    def test_position_size_and_missing_monitor(self):
        # Keep the test frame smaller than Qt's 800 x 800 offscreen screen.
        for point in (QPoint(95, 111), QPoint(8000, 4000)):
            first = QWidget()
            first.resize(520, 340)
            first.move(point)
            first.show()
            QTest.qWait(15)
            save_geometry(self.settings(), "main", first)
            first.close()
            second = QWidget()
            restore_geometry(self.settings(), "main", second)
            second.show()
            QTest.qWait(20)
            self.assertEqual(second.size(), QSize(520, 340))
            if point.x() == 95:
                self.assertEqual(second.pos(), point)
            self.assertTrue(second.screen().availableGeometry().contains(second.frameGeometry()))
            second.close()

    def test_login_and_locked_exit_preserve_separate_locations(self):
        store = WatchlistDB(":memory:")
        self.addCleanup(store.close)
        positions = []

        def cancel():
            dialog = self.app.activeModalWidget()
            positions.append(dialog.pos())
            dialog.move(125, 160)
            dialog.reject()

        for _ in range(2):
            QTimer.singleShot(20, cancel)
            self.assertFalse(login(store.db, self.settings()))
        self.assertEqual(positions[-1], QPoint(125, 160))
        window = self.main_window()
        window.move(45, 66)
        QTest.qWait(15)
        before = window.saveGeometry()
        window.session.lock()
        QTest.qWait(15)
        dialog = window.session.unlock_dialog
        self.assertEqual(dialog.pos(), QPoint(125, 160))
        dialog.move(135, 176)
        with patch.object(QApplication, "quit"):
            dialog.reject()
        self.assertEqual(self.settings().value("geometry/main"), before)
        self.assertEqual(self.settings().value("geometry/login"), dialog.saveGeometry())
