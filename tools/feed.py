"""Read-only Tiger OpenAPI connector and background workers for the GUI."""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import suppress
from queue import SimpleQueue
from threading import Event, Thread
from time import monotonic, sleep

from app_paths import AppPaths
from market import MARKETS, RANGES, STOCKS, bars_from_frame, market_of, push_quote, snapshots
from tiger_config import new_tiger_config
from watchlist import WatchlistDB


class FeedError(Exception):
    """Message safe to show in the application."""


def permission_denied(exc):
    msg = str(getattr(exc, "msg", "")).lower()
    return "permission denied" in msg or "无行情权限" in msg


def describe_error(exc):
    if isinstance(exc, FeedError):
        return str(exc)
    if isinstance(exc, ImportError):
        return "行情依赖缺失，请安装 requirements.txt"
    # Never echo SDK exceptions, request URLs, or response bodies to the user.
    msg = str(getattr(exc, "msg", "")).lower()
    code = str(getattr(exc, "code", ""))
    if "us market" in msg and "permission" in msg:
        return "本账号未获美股实时行情权限"
    if "current device" in msg and "permission" in msg:
        return "当前设备未获授权，可用 ./run.sh --claim 切换行情主设备"
    if code == "5" or "rate limit" in msg:
        return "接口请求过于频繁，请稍后刷新"
    if "permission" in msg or "权限" in msg or "quota" in msg:
        return "请检查该市场的行情权限和历史数据额度"
    if "sign" in msg or "token" in msg or "auth" in msg:
        return "认证失败，请检查老虎配置和密钥"
    if isinstance(exc, OSError) or type(exc).__name__ in {"RequestException", "MaxRetryError"}:
        return "无法连接老虎服务器，请检查网络或 DNS"
    if code.isdigit() and len(code) < 7:
        return f"老虎接口错误 {code}，请检查配置和行情权限"
    return "无法读取行情，请检查配置或使用 --check 自检"


class TigerSource:
    def __init__(self, claim=False):
        from tigeropen.quote.quote_client import QuoteClient

        logger = logging.getLogger("tiger_openapi")
        logger.disabled = True
        self.config = new_tiger_config()
        if not self.config.tiger_id or not self.config.private_key:
            raise FeedError("请在登录页的「设置」中检查老虎 Key 配置文件")
        # Do not revoke a different device's market data access on startup.
        self.client = QuoteClient(self.config, logger=logger, is_grab_permission=claim)
        self.retry_live_at = 0
        self.delay_reason = ""
        self.next_delay_at = 0
        self.cached_delay = []
        self.delay_codes = []

    def names(self, market):
        return dict(self.client.get_symbol_names(market=market, lang="zh_CN"))

    def quotes(self, symbols=STOCKS):
        codes = list(symbols)
        data = []
        for offset in range(0, len(codes), 50):
            batch = codes[offset:offset + 50]
            data.extend(q for q in snapshots(self.client.get_stock_briefs(batch)) if q.symbol in batch)
        if not data:
            raise FeedError("未收到报价，请检查股票代码和行情权限")
        return data

    def snapshot(self, force=False, symbols=STOCKS):
        """Call separately for each market. Only US quotes have a delayed endpoint."""
        codes = list(symbols)
        if market_of(codes[0]) != "US":
            return self.quotes(codes), ""
        if force or monotonic() >= self.retry_live_at:
            try:
                quotes = self.quotes(codes)
            except Exception as exc:
                if not permission_denied(exc):
                    raise
                self.delay_reason = describe_error(exc)
                self.retry_live_at = monotonic() + 300
            else:
                self.retry_live_at = 0
                self.delay_reason = ""
                return quotes, ""

        # Tiger limits delayed requests to 50 symbols and 10 calls per minute.
        if monotonic() >= self.next_delay_at or self.delay_codes != codes:
            data = []
            for offset in range(0, len(codes), 50):
                batch = codes[offset:offset + 50]
                sleep(max(0, self.next_delay_at - monotonic()))
                self.next_delay_at = monotonic() + 6.2
                frame = self.client.get_stock_delay_briefs(batch)
                if frame is not None:
                    rows = frame.rename(columns={"time": "latest_time", "close": "latest_price"})
                    data.extend(q for q in snapshots(rows) if q.symbol in batch)
            self.cached_delay, self.delay_codes = data, codes
        if not self.cached_delay:
            raise FeedError("未收到美股延迟行情，请稍后再试")
        return self.cached_delay, self.delay_reason

    def history(self, symbol, span):
        frame = self.client.get_bars(
            [symbol], period=span.period, limit=span.limit, right="br"
        )
        data = bars_from_frame(frame, symbol, span)
        if not data:
            raise FeedError("暂无历史数据，请检查历史行情权限或额度")
        return data

    def stream(self, output, stop, watch=lambda: tuple(STOCKS)):
        from tigeropen.push.push_client import PushClient

        protocol, host, port = self.config.socket_host_port
        push = PushClient(host, port, use_ssl=protocol == "ssl", client_config=self.config)
        disconnected = Event()
        kicked = Event()

        def on_quote(frame):
            quote = push_quote(frame)
            if quote and quote.symbol in watch() and not stop.is_set() and not disconnected.is_set():
                output.put(("tick", quote))

        def on_kick(*_):
            kicked.set()
            disconnected.set()

        def on_subscribed(frame):
            try:
                status = json.loads(frame.msg)
            except (ValueError, TypeError):
                return  # Wait for the first actual quote to confirm the stream.
            if isinstance(status, dict) and str(status.get("code")) == "0":
                output.put(("stream", True))
            else:
                disconnected.set()

        push.quote_changed = on_quote
        push.subscribe_callback = on_subscribed
        push.disconnect_callback = disconnected.set
        push.kickout_callback = on_kick
        push.error_callback = lambda _: disconnected.set()
        try:
            push.connect(self.config.tiger_id, self.config.private_key)
            subscribed = set()
            while not stop.is_set() and not disconnected.is_set():
                wanted = watch()
                if not wanted:
                    break
                removed = subscribed.difference(wanted)
                added = [code for code in wanted if code not in subscribed]
                if removed:
                    push.unsubscribe_quote(list(removed))
                if added:
                    push.subscribe_quote(added)
                subscribed = set(wanted)
                disconnected.wait(0.25)
        finally:
            output.put(("stream", False))
            with suppress(Exception):
                push.disconnect()
        return not kicked.is_set()


def start_thread(function):
    thread = Thread(target=function, daemon=True, name=function.__name__)
    thread.start()
    return thread


class Feed:
    """Only queues cross the GUI boundary. History requests follow the latest selection."""
    def __init__(self, demo=False, claim=False):
        self.demo = demo
        self.claim = claim
        self.output = SimpleQueue()
        self.stopping = Event()
        self.quote_wake = {m: Event() for m in MARKETS}
        self.live = {m: () for m in MARKETS}
        self.stream_wake = Event()
        self.catalog_requests = SimpleQueue()
        self.history_wake = Event()
        self.alert_history = SimpleQueue()
        self.symbols = tuple(STOCKS)
        self.selection = (self.symbols[0], RANGES[2])
        self.reload_key = None
        self.stream_thread = None

    def start(self):
        start_thread(self._run)

    def close(self):
        self.stopping.set()
        for wake in self.quote_wake.values():
            wake.set()
        self.stream_wake.set()
        self.catalog_requests.put(None)
        self.history_wake.set()
        if self.stream_thread:
            self.stream_thread.join(timeout=0.45)

    def symbols_in(self, market):
        return tuple(s for s in self.symbols if market_of(s) == market)

    def set_symbols(self, symbols):
        old = self.symbols
        if set(old) == set(symbols):
            return  # Changing display order does not require a new subscription.
        self.symbols = tuple(symbols)
        for m, wake in self.quote_wake.items():
            if self.symbols_in(m) != tuple(s for s in old if market_of(s) == m):
                wake.set()

    def select(self, symbol, span, force=False):
        self.selection = (symbol, span)
        if force:
            self.reload_key = (symbol, span.period)
            for wake in self.quote_wake.values():
                wake.set()
        self.history_wake.set()

    def request_minutes(self, symbol):
        self.alert_history.put(symbol)
        self.history_wake.set()

    def _run(self):
        while not self.stopping.is_set():
            try:
                if self.demo:
                    from demo import DemoSource
                    self.source = DemoSource()
                else:
                    self.source = TigerSource(self.claim)
                break
            except Exception as exc:
                self.output.put(("init_error", describe_error(exc)))
                self.quote_wake["US"].wait(30)
                self.quote_wake["US"].clear()
        if self.stopping.is_set():
            return
        start_thread(self._history)
        start_thread(self._catalog)
        for m in MARKETS:
            start_thread(lambda market=m: self._quotes(market))
        if not self.demo:
            self.stream_thread = start_thread(self._stream)

    def _catalog(self):
        while (market := self.catalog_requests.get()) is not None:
            try:
                names = {} if self.demo else self.source.names(market)
            except Exception:
                names = {}  # Manual entry remains available offline.
            self.output.put(("catalog", market, names))

    def _quotes(self, market):
        wake = self.quote_wake[market]
        force = False
        while not self.stopping.is_set():
            wake.clear()
            codes = self.symbols_in(market)
            if not codes:
                self.live[market] = ()
                wake.wait()
                continue
            try:
                if self.demo:
                    quotes, reason = self.source.quotes(codes), ""
                else:
                    quotes, reason = self.source.snapshot(force, codes)
                if codes != self.symbols_in(market):
                    continue
                self.output.put(("quotes", quotes, reason, market))
                symbols = () if reason else tuple(q.symbol for q in quotes)
                if symbols != self.live[market]:
                    self.live[market] = symbols
                    self.stream_wake.set()
                delay = 2 if self.demo else (15 if reason else 5)
            except Exception as exc:
                self.output.put(("quote_error", describe_error(exc), market))
                delay = 15
            force = wake.wait(delay)

    def live_symbols(self):
        return tuple(s for m in MARKETS for s in self.live[m] if s in self.symbols)

    def _stream(self):
        while not self.stopping.is_set():
            self.stream_wake.clear()
            if not self.live_symbols():
                self.stream_wake.wait()
                continue
            try:
                if not self.source.stream(self.output, self.stopping, self.live_symbols):
                    return
            except Exception:
                self.output.put(("stream", False))
            self.stream_wake.wait(30)

    def _history(self):
        # One daily series supplies all three long ranges. Switches within a
        # cached interval require no API call. Bound requests below 60/minute.
        cache = {}
        next_call = 0
        while not self.stopping.is_set():
            self.history_wake.clear()
            symbol, span = self.selection
            key = symbol, span.period
            expires, bars, error = cache.get(key, (0, [], ""))
            if bars or error:
                self.output.put(("history", key, bars, error))
            # Share the chart's cache and rate limit. Visible charts take priority.
            for_alert = not symbol or (expires > monotonic() and self.reload_key != key)
            if for_alert:
                if self.alert_history.empty():
                    self.history_wake.wait(max(0, expires - monotonic()) if symbol else None)
                    continue
                symbol, span = self.alert_history.get(), RANGES[0]
                if symbol not in self.symbols:
                    continue
                key = symbol, span.period
                expires, bars, error = cache.get(key, (0, [], ""))
                if expires > monotonic() and bars:
                    self.output.put(("minutes", symbol, bars))
                    continue
            if self.stopping.wait(max(0, next_call - monotonic())):
                return
            if not for_alert:
                if self.selection != (symbol, span):
                    continue
                self.reload_key = None
            try:
                bars = self.source.history(symbol, span)
                error = ""
            except Exception as exc:
                error = describe_error(exc)
            next_call = monotonic() + (0 if self.demo else 1.1)
            lifetime = 30 if error else (60 if span.interval else 300)
            cache[key] = monotonic() + lifetime, bars, error
            if for_alert:
                self.output.put(("minutes", symbol, bars))


def check(paths=AppPaths()):
    """Read the local watchlist only after authenticating at the terminal."""
    from password import terminal_login
    try:
        store = WatchlistDB(paths.data_file, existing=True)
    except (OSError, sqlite3.Error, ValueError):
        print("无法打开自选数据库，请先运行 ./run.sh 检查路径并设置登录密码。")
        return 1
    try:
        if not terminal_login(store.db):
            return 1
        stocks = store.stocks()
    finally:
        store.close()
    try:
        paths.validate_key()
    except ValueError as exc:
        print(exc)
        return 1
    paths.use_key()
    try:
        source = TigerSource()
    except Exception as exc:
        print(describe_error(exc))
        return 1
    print(f"老虎配置已加载，自选共 {len(stocks)} 只。")
    ok = True
    for market, info in MARKETS.items():
        codes = [s for s in stocks if market_of(s) == market]
        if not codes:
            continue
        try:
            quotes, reason = source.snapshot(symbols=codes)
            if reason or len(quotes) != len(codes):
                ok = False
            if reason:
                print(f"{reason}，已切换到老虎延迟行情。")
            mode = "延迟报价（约 15 分钟）" if reason else "实时快照"
            print(f"{info.label}收到 {len(quotes)}/{len(codes)} 只证券的{mode}。")
            for q in quotes:
                print(f"{q.symbol:6}  {q.price:9.3f} {info.currency}   {q.at:%Y-%m-%d %H:%M:%S %Z}")
            bars = source.history(codes[0], RANGES[-1])
            print(f"{codes[0]} 日线共 {len(bars)} 条，{bars[0].at:%Y-%m-%d} 至 {bars[-1].at:%Y-%m-%d}。")
        except Exception as exc:
            print(f"{info.label}查询失败，" + describe_error(exc))
            ok = False
    return 0 if ok else 1
