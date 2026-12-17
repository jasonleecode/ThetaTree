"""Rolling per-symbol alerts, evaluated on the GUI thread using exchange trade times."""
from dataclasses import dataclass, field
from datetime import datetime
from math import isclose, isfinite

from market import Quote, exchange, market_of
from watchlist import normalize


DIRECTIONS = {0: "涨跌任一", 1: "上涨", -1: "下跌"}


def duration(minutes):
    return f"{minutes // 60} 小时" if minutes % 60 == 0 else f"{minutes} 分钟"


@dataclass
class Rule:
    id: int
    symbol: str
    minutes: int
    metric: str
    direction: int
    threshold: float
    enabled: bool
    last_day: str
    last_side: int

    @property
    def unit(self):
        return "%" if self.metric == "percent" else " " + exchange(self.symbol).currency

    def description(self):
        return f"{duration(self.minutes)}   {DIRECTIONS[self.direction]} ≥ {self.threshold:g}{self.unit}"

    def side(self, change):
        if abs(change) < self.threshold and not isclose(abs(change), self.threshold):
            return 0
        side = 1 if change > 0 else -1
        return side if self.direction in (0, side) else 0


def trading_second(symbol, at):
    """Seconds since today's open, excluding the lunch break."""
    t = at.hour * 3600 + at.minute * 60 + at.second
    elapsed = 0
    for start, end in exchange(symbol).sessions:
        if start * 60 <= t <= end * 60:
            return elapsed + t - start * 60
        elapsed += (end - start) * 60
    return None


@dataclass
class Track:
    day: str
    delayed: bool
    points: dict[int, float] = field(default_factory=dict)
    latest: Quote | None = None
    requested_at: int | None = None


class Alerts:
    def __init__(self, db, request_history, notify):
        self.db = db
        self.request_history = request_history
        self.notify = notify
        self.tracks = {}
        self.reload()

    def reload(self):
        self.rules = [Rule(*row) for row in self.db.execute("""
            SELECT id,symbol,minutes,metric,direction,threshold,enabled,last_day,last_side
            FROM alert_rules ORDER BY id DESC
        """)]
        self.active = {}
        for rule in self.rules:
            if rule.enabled:
                self.active.setdefault(rule.symbol, []).append(rule)
        self.tracks = {s: track for s, track in self.tracks.items() if s in self.active}

    def add(self, symbol, minutes, metric, direction, threshold):
        symbol = normalize(market_of(symbol), symbol or "")
        if not isfinite(threshold) or threshold <= 0 or not 1 <= minutes <= 240:
            raise ValueError("请输入有效的时间和正数阈值")
        with self.db:
            result = self.db.execute("""
                INSERT INTO alert_rules(symbol,minutes,metric,direction,threshold)
                VALUES(?,?,?,?,?)
                ON CONFLICT DO NOTHING
            """, (symbol, minutes, metric, direction, threshold))
            if not result.rowcount:
                raise ValueError("该提醒已存在，请检查下方规则")
        self.reload()

    def enable(self, rule_id, enabled):
        with self.db:
            self.db.execute("UPDATE alert_rules SET enabled=?, last_side=0 WHERE id=?", (enabled, rule_id))
        self.reload()

    def remove(self, rule_id):
        with self.db:
            self.db.execute("DELETE FROM alert_rules WHERE id=?", (rule_id,))
        self.reload()

    def history(self):
        return self.db.execute("SELECT title,message FROM alert_log ORDER BY id DESC LIMIT 100").fetchall()

    def seed(self, symbol, bars, now=None):
        track = self.tracks.get(symbol)
        if not track or not track.latest:
            return
        for bar in bars:
            if bar.at.date() != track.latest.at.date():
                continue
            second = trading_second(symbol, bar.at)
            # Tiger timestamps a minute bar at its start. Never use its close early.
            if second is not None and bar.at.timestamp() + 60 <= track.latest.at.timestamp():
                track.points.setdefault(second + 60, bar.price)
        self.observe(track.latest, track.delayed, now)

    def observe(self, quote, delayed=False, now=None):
        symbol = quote.symbol
        if symbol not in self.active:
            return
        age = (now or datetime.now(quote.at.tzinfo)).timestamp() - quote.at.timestamp()
        second = trading_second(symbol, quote.at)
        if second is None or age < -60 or age > (1200 if delayed else 180):
            return  # Never notify on old closing snapshots.
        day = quote.at.date().isoformat()
        track = self.tracks.get(symbol)
        if track and track.latest and quote.at < track.latest.at:
            return
        if not track or track.day != day or track.delayed != delayed:
            track = self.tracks[symbol] = Track(day, delayed)
        track.points[second] = quote.price
        track.latest = quote
        for rule in self.active[symbol]:
            target = second - rule.minutes * 60
            if target < 0:
                continue
            # Prefer a live observation. A completed minute close can fill a gap.
            base = next((track.points[t] for t in range(target, target - 61, -1) if t in track.points), None)
            if base is None:
                if track.requested_at is None or second - track.requested_at >= 300:
                    track.requested_at = second
                    self.request_history(symbol)
                continue
            change = quote.price - base
            if rule.metric == "percent":
                change = change * 100 / base
            side = rule.side(change)
            if side == (rule.last_side if rule.last_day == day else 0):
                continue
            title = f"{symbol} · {duration(rule.minutes)}{DIRECTIONS[side]} {abs(change):.3f}{rule.unit}"
            info = exchange(symbol)
            message = (f"{quote.at:%Y-%m-%d %H:%M:%S} {info.clock}时间   "
                       f"{base:,.3f} → {quote.price:,.3f} {info.currency}")
            if delayed:
                message += "   ·   延迟约 15 分钟"
            with self.db:
                self.db.execute("UPDATE alert_rules SET last_day=?,last_side=? WHERE id=?",
                                (day, side, rule.id))
                if side:
                    self.db.execute("INSERT INTO alert_log(title,message) VALUES(?,?)", (title, message))
                    self.db.execute("DELETE FROM alert_log WHERE id <= (SELECT MAX(id)-100 FROM alert_log)")
            rule.last_day, rule.last_side = day, side
            if side:
                self.notify(title, message)
