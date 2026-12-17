from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd
from tigeropen.common.exceptions import ApiException

from feed import TigerSource
from market import MARKETS, RANGES, STOCKS, Quote, bars_from_frame, market_of, trade_bucket
from watchlist import WatchlistDB, normalize


class DatabaseTests(TestCase):
    def test_seed_and_round_trip(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "test.sqlite3"
            db = WatchlistDB(path)
            self.assertEqual(db.stocks(), STOCKS)
            db.add("US", " amd ", "美国超微公司")
            db.add("HK", "700", "腾讯控股")
            db.add("HK", "1", "长和")
            db.add("CN", "1", "平安银行")
            with self.assertRaises(ValueError):
                db.add("HK", "00700")
            with self.assertRaises(ValueError):
                db.add("US", "aapl")
            db.remove("US", "META")
            db.close()
            db = WatchlistDB(path)
            self.assertNotIn("META", db.stocks())
            self.assertEqual(list(db.stocks())[-4:], ["AMD", "00700", "00001", "000001"])
            self.assertEqual(db.stocks()["00700"][0], "腾讯控股")
            for code in db.stocks():
                db.remove(market_of(code), code)
            db.close()
            db = WatchlistDB(path)
            self.assertEqual(db.stocks(), {})
            db.close()

    def test_codes(self):
        self.assertEqual(normalize("US", " brk.b "), "BRK.B")
        self.assertEqual(normalize("HK", "700"), "00700")
        self.assertEqual(normalize("CN", "000001"), "000001")
        for market, code in [("HK", "600519"), ("CN", "AAPL"), ("CN", "000000"), ("US", "1"),
                             ("US", "a'b"), ("US", " "), ("HK", "0"), ("OTHER", "AAA")]:
            with self.assertRaises(ValueError):
                normalize(market, code)

    def test_time_zones_and_session_boundaries(self):
        for market, code, end, afternoon in [("HK", "00700", 16, 12), ("CN", "600519", 15, 11)]:
            zone = MARKETS[market].zone
            start = datetime(2026, 12, 17, tzinfo=zone)
            times = [(0, 0), (9, 30), (12, 10), (13, 0), (15, 30)]
            frame = pd.DataFrame([{"symbol": code, "time": start.replace(hour=h, minute=m).timestamp() * 1000,
                                   "close": 33} for h, m in times])
            bars = bars_from_frame(frame, code, RANGES[0])
            self.assertEqual([b.at.hour for b in bars], [9, 13, 15] if market == "HK" else [9, 13])
            self.assertEqual(bars_from_frame(frame.iloc[:1], code, RANGES[-1])[0].at, start)
            closing = Quote(code, start.replace(hour=end), 38)
            self.assertEqual(trade_bucket(closing, RANGES[1]).strftime("%H:%M"), f"{end-1}:55")
            lunch = Quote(code, start.replace(hour=afternoon, minute=45), 38)
            self.assertIsNone(trade_bucket(lunch, RANGES[0]))

    def test_delayed_us_data_does_not_block_asian_quotes(self):
        with patch("tigeropen.tiger_open_config.TigerOpenClientConfig"), \
             patch("tigeropen.quote.quote_client.QuoteClient"):
            source = TigerSource()
        source.client.get_stock_briefs.side_effect = [
            ApiException(4, "4000:permission denied"),
            pd.DataFrame([dict(symbol="00700", latest_time=1797489454349, latest_price=343)]),
            pd.DataFrame([dict(symbol="600519", latest_time=1797489454000, latest_price=1506)]),
        ]
        source.client.get_stock_delay_briefs.return_value = pd.DataFrame([
            dict(symbol="AMD", time=1797454800000, close=100),
        ])
        quotes, reason = source.snapshot(symbols=("AMD",))
        self.assertTrue(reason)
        self.assertEqual(quotes[0].symbol, "AMD")
        for code in ("00700", "600519"):
            quotes, reason = source.snapshot(symbols=(code,))
            self.assertFalse(reason)
            self.assertEqual(quotes[0].symbol, code)
            self.assertEqual(quotes[0].at.hour, 14)
        source.client.get_stock_delay_briefs.assert_called_once_with(["AMD"])
