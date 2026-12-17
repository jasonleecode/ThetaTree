from datetime import datetime
from decimal import Decimal
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from alerts import Alerts
from market import Quote, STOCKS, exchange
from positions import ManualPositions, PositionSync, TigerPositions, from_tiger
from watchlist import WatchlistDB


class PositionTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "p.sqlite3"
        self.store = WatchlistDB(self.path)
        self.addCleanup(self.store.close)
        self.records = ManualPositions(self.store.db)

    def test_local_positions_keep_exact_values_across_restart(self):
        first = self.records.save(" X ", "US", "amd", "0.01234567", "98.12345678")
        second = self.records.save("Y", "US", "AMD", "2", "90", "1.5")
        self.records.save("X", "HK", "700", "200", "88")
        self.records.save("X", "CN", "1", "300", "7")
        self.store.close()
        db = WatchlistDB(self.path)
        self.addCleanup(db.close)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        records = ManualPositions(db.db)
        a, b, hk, cn = records.read()
        self.assertEqual((a.platform, b.platform, hk.symbol, cn.symbol), ("X", "Y", "00700", "000001"))
        self.assertEqual((a.quantity, a.cost, a.salable),
                         (Decimal("0.01234567"), Decimal("98.12345678"), None))
        self.assertEqual(b.salable, Decimal("1.5"))
        self.assertEqual([r.currency for r in (a, b, hk, cn)], ["USD", "USD", "HKD", "CNY"])
        with self.assertRaises(ValueError):
            records.save("x", "US", "AMD", "1", "0", local_id=second)
        self.assertEqual(records.read()[1], b)
        records.save("X", "US", "amd", "8.5", "82", "8", local_id=first)
        records.delete(second)
        self.assertEqual(records.read()[0].quantity, Decimal("8.5"))
        self.assertEqual(len(records.read()), 3)
        self.assertEqual(db.stocks(), STOCKS)

    def test_invalid_input_rejected(self):
        for platform, symbol, qty, cost, available in [
            ("", "AMD", "5", "10", ""), ("A", "7", "1", "1", ""),
            ("B", "AMD", "0", "7", ""), ("C", "AMD", "2", "-1", ""),
            ("D", "AMD", "1.2", "1", "1.3"), ("E", "AMD", "NaN", "1", ""),
            ("F", "AMD", "1", "Infinity", ""), ("G", "AMD", "1", "1", "-1"),
            ("H", "AMD", "1.000000001", "2", ""), ("I", "AMD", "1", "1e1000", ""),
        ]:
            with self.assertRaises(ValueError):
                self.records.save(platform, "US", symbol, qty, cost, available)
        self.assertEqual(self.records.read(), [])

    def test_demo_records_cannot_expose_or_replace_real_manual_holdings(self):
        self.records.save("personal", "US", "AMD", "2", "5")
        preview = WatchlistDB(self.path, demo=True)
        records = ManualPositions(preview.db)
        self.assertEqual(records.read(), [])
        records.save("demo", "HK", "1", "100", "80")
        self.assertEqual(records.read()[0].platform, "demo")
        preview.close()
        self.assertEqual([row.platform for row in self.records.read()], ["personal"])

    def test_manual_valuation_and_unknowns(self):
        self.records.save("A", "US", "AMD", "1.5", "85.25", "0")
        self.records.save("B", "US", "AMD", "-2", "90")
        long, short = self.records.read()
        at = datetime.now(exchange("AMD").zone)
        quote = Quote("AMD", at, 91.25, 93.5)
        self.assertIsNone(long.value)
        self.assertIsNone(long.quoted(Quote("AAPL", at, 99)).price)
        self.assertIsNone(long.quoted(Quote("AMD", at, 100)).today)
        valued = long.quoted(quote)
        self.assertEqual((valued.value, valued.pnl, valued.today),
                         (Decimal("136.875"), Decimal(9), Decimal("-3.375")))
        self.assertEqual(short.quoted(quote).pnl, Decimal("-2.5"))
        self.assertIsNone(self.records.read()[0].price)

    def test_migrate_v3_preserves_alert_state_and_watchlist(self):
        self.store.set_pinned("TQQQ", True)
        self.store.db.executescript("""
            DROP TABLE app_login;
            DROP TABLE manual_positions;
            DROP TABLE alert_rules;
            CREATE TABLE alert_rules(id INTEGER PRIMARY KEY,
                stock_id INTEGER REFERENCES watchlist(id) ON DELETE CASCADE,
                minutes INTEGER, metric TEXT, direction INTEGER, threshold REAL,
                enabled INTEGER, last_day TEXT, last_side INTEGER);
            INSERT INTO alert_rules SELECT 12,id,30,'percent',-1,3,0,'2026-02-15',-1
                FROM watchlist WHERE symbol='TQQQ';
            INSERT INTO alert_log VALUES (1, 'title', 'message');
            PRAGMA user_version=3;
        """)
        self.store.close()
        store = WatchlistDB(self.path)
        self.addCleanup(store.close)
        self.assertEqual(store.pinned(), {"TQQQ"})
        self.assertEqual(store.db.execute("PRAGMA user_version").fetchone(), (5,))
        self.assertEqual(store.db.execute("SELECT * FROM alert_rules").fetchone(),
                         (12, "TQQQ", 30, "percent", -1, 3, 0, "2026-02-15", -1))
        alerts = Alerts(store.db, None, None)
        self.assertEqual(alerts.history(), [("title", "message")])
        alerts.add("AMD", 5, "price", 1, 1)
        self.assertIn("AMD", alerts.active)
        self.assertNotIn("AMD", store.stocks())
        self.assertEqual(store.db.execute("PRAGMA integrity_check").fetchone(), ("ok",))


class AccountTests(TestCase):
    def test_account_isolation_and_read_only_requests(self):
        from tigeropen.common.consts import Currency, Market, SecurityType
        cfg = SimpleNamespace(account="222", is_paper=True)
        live = Mock()
        paper = Mock()
        lookup, client = Mock(), Mock()
        lookup.get_managed_accounts.return_value = [
            SimpleNamespace(account="222"), SimpleNamespace(account="111")]
        client.get_positions.return_value = []
        source = TigerPositions()
        with patch("tigeropen.tiger_open_config.TigerOpenClientConfig",
                   side_effect=[cfg, live, cfg, paper]), \
             patch("tigeropen.tiger_open_config.AccountUtil.is_paper_account", side_effect=lambda a: a == "222"), \
             patch("tigeropen.trade.trade_client.TradeClient", side_effect=[lookup, client, lookup, client]):
            self.assertEqual(source.read(False), ([], ""))
            self.assertEqual((live.account, live.is_paper), ("111", False))
            client.get_positions.assert_called_once_with(account="111", sec_type=SecurityType.STK,
                                                         market=Market.ALL, currency=Currency.ALL)
            source.read(False)
            lookup.get_managed_accounts.assert_called_once()
            source.read(True)
            self.assertEqual((paper.account, paper.is_paper), ("222", True))
            self.assertEqual((cfg.account, cfg.is_paper), ("222", True))
            client.get_positions.return_value = None
            with self.assertRaises(ValueError):
                source.read(False)
        self.assertEqual({c[0] for c in client.method_calls}, {"get_positions"})

    def test_fractional_broker_fields_and_zero(self):
        row = SimpleNamespace(contract=SimpleNamespace(symbol="700", currency="HKD"),
                              quantity=-150, position_qty=-1.5, position_scale=2, salable_qty=0,
                              market_value=-300, average_cost=205, market_price=200,
                              unrealized_pnl=7.5, today_pnl=0)
        holding = from_tiger(row, "example")
        self.assertEqual((holding.symbol, holding.quantity, holding.salable), ("00700", Decimal("-1.5"), 0))
        self.assertEqual(holding.today, 0)
        self.assertIsNone(holding.local_id)
        self.assertIs(holding.quoted(Quote("00700", datetime.now(), 909)), holding)
        row.position_qty = None
        self.assertEqual(from_tiger(row, "example").quantity, Decimal("-1.5"))
        row.position_qty = 0
        self.assertIsNone(from_tiger(row, "example"))
        row.position_qty = 1
        row.contract.currency = "AUD"
        with self.assertRaises(ValueError):
            from_tiger(row, "example")

    def test_worker_sanitizes_api_error_and_shuts_down(self):
        output = SimpleQueue()
        worker = PositionSync(output, False)
        worker.reader.read = Mock(side_effect=ValueError("secret values"))
        self.assertIsNone(worker.thread)
        worker.request((1, False))
        result = output.get(timeout=2)
        worker.close()
        worker.thread.join(timeout=1)
        self.assertFalse(worker.thread.is_alive())
        self.assertEqual(result[:3], ("positions", (1, False), None))
        self.assertNotIn("secret", result[3])
