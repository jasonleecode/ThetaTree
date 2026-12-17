"""Stocks and bars in the local time of each exchange."""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class MarketInfo:
    label: str
    currency: str
    zone: ZoneInfo
    clock: str
    # Exchange-local regular sessions, in minutes after midnight.
    sessions: tuple[tuple[int, int], ...]


MARKETS = {
    "US": MarketInfo("美股", "USD", ET, "美东", ((570, 960),)),
    "HK": MarketInfo("港股", "HKD", ZoneInfo("Asia/Hong_Kong"), "香港", ((570, 720), (780, 960))),
    "CN": MarketInfo("A 股", "CNY", ZoneInfo("Asia/Shanghai"), "北京", ((570, 690), (780, 900))),
}


def market_of(symbol):
    """Tiger wire codes are disjoint: 5 digits for HK, 6 for mainland, letters for US."""
    if symbol and symbol.isdigit():
        return "HK" if len(symbol) == 5 else "CN"
    return "US"


def exchange(symbol):
    return MARKETS[market_of(symbol)]


# Only the initial seed for a new database.
STOCKS = {
    "AAPL": ("苹果", "Apple Inc."),
    "MSFT": ("微软", "Microsoft"),
    "NVDA": ("英伟达", "NVIDIA"),
    "GOOGL": ("谷歌", "Alphabet Class A"),
    "AMZN": ("亚马逊", "Amazon"),
    "META": ("Meta 平台", "Meta Platforms"),
    "TSLA": ("特斯拉", "Tesla"),
    "TQQQ": ("三倍做多纳指100", "ProShares UltraPro QQQ"),
}


@dataclass(frozen=True)
class Range:
    label: str
    period: str
    limit: int
    days: int = 0
    months: int = 0

    @property
    def interval(self):
        return 0 if self.period == "day" else int(self.period.removesuffix("min"))

    @property
    def resolution(self):
        return f"{self.interval} 分钟" if self.interval else "日线"


RANGES = (
    Range("1天", "1min", 410, days=1),
    Range("1周", "5min", 440, days=5),
    Range("1个月", "30min", 350, months=1),
    Range("半年", "day", 560, months=6),
    Range("1年", "day", 560, months=12),
    Range("2年", "day", 560, months=24),
)


@dataclass(frozen=True)
class Quote:
    symbol: str
    at: datetime
    price: float
    prev: float | None = None
    opening: float | None = None
    high: float | None = None
    low: float | None = None
    volume: float | None = None

    @property
    def percent(self):
        return (self.price / self.prev - 1) * 100 if self.prev else None


@dataclass(frozen=True)
class Bar:
    at: datetime
    price: float
    volume: float | None = None
    high: float | None = None
    low: float | None = None


def positive(value):
    try:
        n = float(value)
        return n if isfinite(n) and n > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def local_time(value, symbol):
    n = positive(value)
    if n is None:
        return None
    try:
        return datetime.fromtimestamp(n / 1000 if n >= 10**11 else n, exchange(symbol).zone)
    except (ValueError, OSError, OverflowError):
        return None


def snapshots(frame):
    quotes = []
    if frame is None or frame.empty:
        return quotes
    for row in frame.to_dict("records"):
        symbol = row.get("symbol")
        if not isinstance(symbol, str) or not symbol:
            continue
        stamp = local_time(row.get("latest_time"), symbol)
        price = positive(row.get("latest_price"))
        if stamp and price:
            quotes.append(Quote(symbol, stamp, price, *(
                positive(row.get(k)) for k in ("pre_close", "open", "high", "low", "volume")
            )))
    return quotes


def push_quote(frame):
    # Extended-hours prices have a different reference close and session volume.
    if not frame.symbol or frame.hourTradingTag:
        return None
    stamp = local_time(frame.latestPriceTimestamp or frame.timestamp, frame.symbol)
    price = positive(frame.latestPrice)
    if stamp and price:
        return Quote(frame.symbol, stamp, price, positive(frame.preClose),
                     positive(frame.open), positive(frame.high), positive(frame.low),
                     positive(frame.volume))
    return None


def merge_quote(old: Quote | None, new: Quote):
    """A slow snapshot must not undo a later push or erase missing fields."""
    if old is None or old.at.date() != new.at.date():
        return old if old and old.at > new.at else new
    first, last = (old, new) if old.at <= new.at else (new, old)
    return replace(last, prev=last.prev or first.prev, opening=last.opening or first.opening,
                   high=last.high or first.high, low=last.low or first.low,
                   volume=last.volume or first.volume)


def bars_from_frame(frame, symbol: str, span: Range):
    by_time = {}
    if frame is None or frame.empty:
        return []
    for row in frame.to_dict("records"):
        stamp = local_time(row.get("time"), symbol)
        close = positive(row.get("close"))
        if not stamp or not close or row.get("symbol", symbol) != symbol:
            continue
        if span.interval and not any(a <= stamp.hour * 60 + stamp.minute < b for a, b in exchange(symbol).sessions):
            continue
        by_time[stamp] = Bar(stamp, close, positive(row.get("volume")),
                             positive(row.get("high")), positive(row.get("low")))
    return [by_time[t] for t in sorted(by_time)]


def months_ago(day: date, months: int):
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def trade_bucket(quote, span):
    stamp = quote.at.replace(second=0, microsecond=0)
    minute = stamp.hour * 60 + stamp.minute
    sessions = exchange(quote.symbol).sessions
    for start, end in sessions:
        if start <= minute <= end:
            if not span.interval:
                return stamp.replace(hour=0, minute=0)
            # The closing print belongs to the preceding bar, including at lunch.
            if minute == end:
                stamp -= timedelta(minutes=1)
            return stamp.replace(minute=stamp.minute // span.interval * span.interval)
    return None


def series(bars: list[Bar], span: Range, quote: Quote | None):
    """Overlay the current trade on a copy. Keep the untrimmed cache immutable."""
    if not bars:
        return []
    result = bars.copy()
    last = result[-1]
    stamp = trade_bucket(quote, span) if quote and quote.at >= last.at else None
    if stamp:
        if stamp == last.at or (not span.interval and stamp.date() == last.at.date()):
            result.pop()
        elif stamp > last.at:
            last = Bar(stamp, quote.price)
        else:
            last = None
        if last:
            volume = last.volume if span.interval else quote.volume or last.volume
            high = last.high if span.interval else quote.high or last.high
            low = last.low if span.interval else quote.low or last.low
            result.append(Bar(last.at, quote.price, volume,
                              max(quote.price, high or last.price),
                              min(quote.price, low or last.price)))
    if span.days:
        sessions = sorted({b.at.date() for b in result})
        start = sessions[-min(len(sessions), span.days)]
    else:
        start = months_ago(result[-1].at.date(), span.months)
    return [bar for bar in result if bar.at.date() >= start]
