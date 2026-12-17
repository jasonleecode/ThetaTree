import json
from datetime import date, datetime, timedelta
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import pandas as pd
from tigeropen.common.exceptions import ApiException, RequestException
from tigeropen.push.pb.QuoteBasicData_pb2 import QuoteBasicData
from tigeropen.tiger_open_config import TigerOpenClientConfig
from urllib3 import PoolManager

from feed import TigerSource, describe_error
from market import (
    ET, MARKETS, RANGES, STOCKS, Bar, Quote, bars_from_frame, merge_quote, months_ago,
    push_quote, series, snapshots,
)


def ms(at):
    return int(at.timestamp() * 1000)


DAY = datetime(2025, 3, 10, 9, 30, tzinfo=ET)


class MarketTests(TestCase):
    def test_dates_dst_and_calendar_boundaries(self):
        self.assertEqual(months_ago(date(2024, 2, 29), 24), date(2022, 2, 28))
        self.assertEqual(months_ago(date(2024, 3, 31), 1), date(2024, 2, 29))
        bars = [Bar(DAY - timedelta(days=i), 100) for i in range(800, -1, -1)]
        for span in RANGES[2:]:
            actual = series(bars, span, None)
            self.assertEqual(actual[0].at.date(), months_ago(DAY.date(), span.months))
            self.assertEqual(actual[-1].at, DAY)

    def test_trading_sessions_not_wall_clock_days(self):
        sessions = [DAY - timedelta(days=i) for i in (7, 6, 5, 4, 3, 0)]
        rows = [dict(time=ms(t), close=120, volume=15) for t in reversed(sessions)]
        rows += [dict(time=ms(DAY), close=125), dict(time=ms(DAY), close=float("nan")),
                 dict(time=ms(DAY - timedelta(minutes=1)), close=88)]
        bars = bars_from_frame(pd.DataFrame(rows), "AAPL", RANGES[0])
        self.assertEqual([b.at for b in bars], sessions)
        self.assertEqual(bars[-1].price, 125)
        self.assertEqual(len(series(bars, RANGES[0], None)), 1)
        self.assertEqual(len(series(bars, RANGES[1], None)), 5)
        self.assertNotEqual(bars[0].at.utcoffset(), bars[-1].at.utcoffset())

    def test_intraday_overlay_and_close_do_not_mutate_cache(self):
        raw = [Bar(DAY, 100, 20)]
        q = Quote("AAPL", DAY + timedelta(minutes=4), 101, volume=1000)
        current = series(raw, RANGES[1], q)
        self.assertEqual(current[-1].volume, 20)
        self.assertEqual(current[-1].price, 101)
        self.assertEqual(raw[0].price, 100)
        close = Quote("AAPL", DAY.replace(hour=16, minute=0), 107)
        last = series(raw, RANGES[1], close)[-1]
        self.assertEqual(last.at.strftime("%H:%M"), "15:55")
        self.assertIsNone(last.volume)
        self.assertEqual(series(raw, RANGES[0], Quote("AAPL", DAY.replace(hour=18), 9)), raw)

    def test_push_merge_delayed_snapshot_and_missing_fields(self):
        frame = QuoteBasicData(symbol="AAPL", latestPrice=112, latestPriceTimestamp=ms(DAY) + 100)
        live = push_quote(frame)
        old = Quote("AAPL", DAY, 99, prev=100, opening=98)
        self.assertEqual(merge_quote(live, old), merge_quote(old, live))
        self.assertEqual(merge_quote(live, old).price, 112)
        self.assertAlmostEqual(merge_quote(live, old).percent, 12.0)
        frame.hourTradingTag = "AfterHours"
        self.assertIsNone(push_quote(frame))
        self.assertIsNone(push_quote(QuoteBasicData(symbol="AAPL", timestamp=ms(DAY))))
        self.assertFalse(snapshots(pd.DataFrame([dict(symbol="AAPL", latest_time=ms(DAY), latest_price=0)])))

    def test_errors_never_echo_raw_response(self):
        for exc in [RequestException("do-not-display"), ApiException(4, "do-not-display"),
                    ValueError("do-not-display")]:
            self.assertNotIn("do-not-display", describe_error(exc))
        self.assertIn("--claim", describe_error(ApiException(4,
            "4000:permission denied(current device does not have permission)")))


class TigerSDKTests(TestCase):
    def test_shared_pool_retains_connections_for_parallel_workers(self):
        with PoolManager() as manager, \
             patch("tigeropen.common.util.web_utils.http_pool", manager), \
             patch("tigeropen.tiger_open_config.TigerOpenClientConfig"), \
             patch("tigeropen.quote.quote_client.QuoteClient"):
            TigerSource()
            pool = manager.connection_from_url("https://tiger.invalid/")
            # Borrow and return connections without opening any network sockets.
            count = len(MARKETS) + 3
            with self.assertNoLogs("urllib3.connectionpool", level="WARNING"):
                for _ in range(2):
                    connections = [pool._get_conn(timeout=0) for _ in range(count)]
                    for connection in connections:
                        pool._put_conn(connection)
            self.assertEqual(pool.num_connections, count)

    def test_delayed_quotes_and_recovering_live_access(self):
        with patch("tigeropen.tiger_open_config.TigerOpenClientConfig"), \
             patch("tigeropen.quote.quote_client.QuoteClient"):
            source = TigerSource()
        denied = ApiException(4, "4000:permission denied(Current user and device do not have permissions in the US market)")
        live = pd.DataFrame([dict(symbol="AAPL", latest_time=ms(DAY), latest_price=104)])
        source.client.get_stock_briefs.side_effect = [denied, live]
        source.client.get_stock_delay_briefs.return_value = pd.DataFrame([
            dict(symbol="AAPL", time=ms(DAY), close=103, pre_close=100, volume=1234)
        ])
        quotes, reason = source.snapshot()
        self.assertIn("美股实时行情权限", reason)
        self.assertNotIn("--claim", reason)
        self.assertEqual((quotes[0].at, quotes[0].price, quotes[0].volume), (DAY, 103, 1234))
        self.assertEqual(source.snapshot(), (quotes, reason))
        source.client.get_stock_delay_briefs.assert_called_once()
        current, reason = source.snapshot(force=True)
        self.assertFalse(reason)
        self.assertEqual(current[0].price, 104)
        self.assertEqual(source.retry_live_at, 0)

    def test_real_sdk_request_and_parsing_offline(self):
        # Exercise the installed QuoteClient down to its transport boundary.
        with TemporaryDirectory() as directory, patch.dict("os.environ", {}, clear=True):
            cfg = TigerOpenClientConfig(enable_dynamic_domain=False, props_path=directory)
            cfg.tiger_id = "test"
            cfg.private_key = "placeholder"
            with patch("tigeropen.tiger_open_config.TigerOpenClientConfig", return_value=cfg):
                source = TigerSource()
        with patch("tigeropen.tiger_open_client.TigerOpenClient.execute") as execute:
            execute.return_value = {"code": 0, "data": [{
                "symbol": "AAPL", "latestTime": ms(DAY), "latestPrice": 125.1,
                "preClose": 122.2, "open": 123, "volume": 100,
            }]}
            q = source.quotes()[0]
            self.assertEqual((q.price, q.at, q.prev), (125.1, DAY, 122.2))
            params = execute.call_args.args[0].get_params()
            self.assertEqual(params["method"], "quote_real_time")
            self.assertEqual(json.loads(params["biz_content"])["symbols"], list(STOCKS))
            execute.return_value = {"code": 0, "data": [{"symbol": "TQQQ", "items": [
                {"time": ms(DAY), "close": 90, "volume": 123, "high": 91, "low": 89}
            ]}]}
            for span in RANGES:
                bar = source.history("TQQQ", span)[0]
                self.assertEqual((bar.price, bar.high, bar.low), (90, 91, 89))
                request = execute.call_args.args[0].get_params()
                self.assertEqual(request["method"], "kline")
                args = json.loads(request["biz_content"])
                self.assertEqual((args["period"], args["right"], args["limit"]),
                                 (span.period, "br", span.limit))

    def test_stream_subscription_and_shutdown(self):
        source = TigerSource.__new__(TigerSource)
        source.config = SimpleNamespace(socket_host_port=("ssl", "test", 1), tiger_id="test", private_key="test")
        output, stop = SimpleQueue(), Event()
        with patch("tigeropen.push.push_client.PushClient") as cls:
            push = cls.return_value

            def simulate(symbols):
                self.assertEqual(symbols, list(STOCKS))
                push.subscribe_callback(SimpleNamespace(msg='{"code":0}'))
                push.quote_changed(QuoteBasicData(symbol="MSFT", latestPrice=123, timestamp=ms(DAY)))
                push.disconnect_callback()

            push.subscribe_quote.side_effect = simulate
            self.assertTrue(source.stream(output, stop))
            self.assertEqual(output.get_nowait(), ("stream", True))
            self.assertEqual(output.get_nowait()[1].symbol, "MSFT")
            self.assertEqual(output.get_nowait(), ("stream", False))
            push.disconnect.assert_called_once()
