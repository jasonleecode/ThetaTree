import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from alerts import Alerts, trading_second
from market import Bar, Quote, exchange
from watchlist import WatchlistDB


class AlertTests(TestCase):
    def setUp(self):
        self.store = WatchlistDB(":memory:")
        self.addCleanup(self.store.close)
        self.messages = []
        self.requests = []
        self.alerts = Alerts(self.store.db, self.requests.append, lambda *args: self.messages.append(args))
        self.start = datetime(2026, 12, 17, 9, 30, tzinfo=exchange("AAPL").zone)

    def send(self, minute, price):
        at = self.start + timedelta(minutes=minute)
        self.alerts.observe(Quote("AAPL", at, price), now=at)

    def test_crossing_disarm_rearm_and_restart(self):
        self.alerts.add("AAPL", 30, "percent", 0, 3.0)
        with self.assertRaises(ValueError):
            self.alerts.add("AAPL", 30, "percent", 0, 3.0)
        for i in range(6):
            self.send(i, 200)
        self.send(30, 206)
        self.send(31, 207)
        self.assertEqual(len(self.messages), 1)
        self.alerts = Alerts(self.store.db, self.requests.append, lambda *args: self.messages.append(args))
        self.send(2, 200)
        self.send(3, 200)
        self.send(4, 200)
        self.send(32, 209)
        self.assertEqual(len(self.messages), 1)
        self.send(33, 202)
        self.send(34, 192)
        self.assertIn("下跌", self.messages[-1][0])
        self.assertEqual(len(self.alerts.history()), 2)
        self.assertEqual(self.alerts.history(), self.messages[::-1])
        self.send(1440, 200)
        self.send(1470, 190)
        self.assertEqual(len(self.messages), 3)

    def test_price_direction_and_pause(self):
        self.alerts.add("AAPL", 60, "price", -1, 5)
        self.send(0, 100)
        self.send(1, 100)
        self.send(60, 106)
        self.assertFalse(self.messages)
        self.send(61, 95)
        self.assertIn("USD", self.messages[-1][0])
        rule = self.alerts.rules[0]
        self.alerts.enable(rule.id, False)
        self.assertFalse(self.alerts.active)
        self.alerts.enable(rule.id, True)
        self.assertIn("AAPL", self.alerts.active)
        self.store.remove("US", "AAPL")
        self.alerts.reload()
        self.assertFalse(self.alerts.rules)

    def test_history_fallback_and_time_guards(self):
        self.alerts.add("AAPL", 30, "percent", 1, 2)
        at = self.start + timedelta(minutes=45)
        q = Quote("AAPL", at, 103)
        self.alerts.observe(q, now=at + timedelta(days=1))
        self.assertFalse(self.requests)
        now = at + timedelta(minutes=15)
        self.alerts.observe(q, delayed=True, now=now)
        self.assertEqual(self.requests, ["AAPL"])
        self.assertFalse(self.messages)
        self.alerts.seed("AAPL", [Bar(q.at - timedelta(days=1, minutes=31), 100),
                                  Bar(q.at - timedelta(minutes=30), 99)], now=now)
        self.assertFalse(self.messages)
        self.alerts.seed("AAPL", [Bar(q.at - timedelta(minutes=31), 100)], now=now)
        self.assertEqual(len(self.messages), 1)
        self.assertIn("延迟", self.messages[-1][1])
        self.assertIn("3.000%", self.messages[-1][0])

    def test_lunch_break_is_excluded(self):
        self.store.add("CN", "600519")
        self.alerts.add("600519", 30, "price", 1, 5)
        at = datetime(2026, 12, 17, 11, 15, tzinfo=exchange("600519").zone)
        last = at.replace(hour=13)
        self.assertEqual(trading_second("600519", last) - trading_second("600519", at), 1800)
        self.assertIsNone(trading_second("600519", at.replace(hour=12)))
        self.alerts.observe(Quote("600519", at, 110), now=at)
        self.alerts.observe(Quote("600519", last, 117), now=last)
        self.assertIn("CNY", self.messages[0][1])


class MigrationTests(TestCase):
    def test_upgrade_v1_and_persistent_pinned_order(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "v1.sqlite3"
            db = sqlite3.connect(path)
            db.executescript("""
                CREATE TABLE watchlist(id INTEGER PRIMARY KEY, market TEXT, symbol TEXT,
                    name TEXT, full_name TEXT, added_at TEXT, UNIQUE(market, symbol));
                INSERT INTO watchlist VALUES(2,'US','AAPL','苹果','','first'),
                    (3,'HK','00700','腾讯控股','','second'),(5,'US','AMD','超微','','third'),
                    (8,'CN','600519','贵州茅台','','fourth'),(9,'US','TQQQ','纳指','','fifth');
                PRAGMA user_version=1;
            """)
            db.close()
            store = WatchlistDB(path)
            original = ["AAPL", "00700", "AMD", "600519", "TQQQ"]
            self.assertEqual(list(store.stocks()), original)
            store.move("TQQQ", 0, "US")
            moved = ["TQQQ", "00700", "AAPL", "600519", "AMD"]
            self.assertEqual(list(store.stocks()), moved)
            store.set_pinned("600519", True)
            store.set_pinned("AMD", True)
            self.assertEqual(list(store.stocks())[:2], ["AMD", "600519"])
            store.move("600519", 0)
            store.move("TQQQ", 0)
            store.close()
            store = WatchlistDB(path)
            self.assertEqual(list(store.stocks())[:3], ["600519", "AMD", "TQQQ"])
            self.assertEqual(store.pinned(), {"600519", "AMD"})
            for s in store.pinned():
                store.set_pinned(s, False)
            self.assertEqual(list(store.stocks()), moved)
            store.add("US", "INTC")
            self.assertEqual(list(store.stocks()), moved + ["INTC"])
            self.assertEqual(store.db.execute("SELECT added_at FROM watchlist WHERE id=3").fetchone(), ("second",))
            store.close()
