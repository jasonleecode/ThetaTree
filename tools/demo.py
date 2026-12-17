"""Synthetic data for the explicit --demo mode. No credentials or network."""
from datetime import datetime, timedelta
from functools import lru_cache
from math import sin
from random import Random

from market import ET, STOCKS, Bar, Quote, exchange

PRICES = (234.82, 418.79, 142.68, 196.21, 224.63, 638.75, 354.11, 85.26)
CHANGES = (1.84, -0.62, 3.21, 0.76, -1.15, 2.02, -2.46, 2.87)
SESSION = datetime(2025, 12, 12, tzinfo=ET)


@lru_cache(maxsize=8)
def daily(symbol):
    """Use the same closes for every interval, including the previous session."""
    i = list(STOCKS).index(symbol) if symbol in STOCKS else None
    rng = Random(symbol)
    cursor = SESSION.replace(tzinfo=exchange(symbol).zone)
    price = PRICES[i] if i is not None else rng.uniform(10, 200)
    change = CHANGES[i] if i is not None else rng.uniform(-3, 3)
    bars = []
    while len(bars) < 560:
        if cursor.weekday() < 5:
            bars.append(Bar(cursor, price, rng.randrange(24_000_000, 79_000_000)))
            if len(bars) == 1:
                price /= 1 + change / 100
            else:
                price *= 1 + rng.gauss(-0.0006, 0.012)
        cursor -= timedelta(days=1)
    return bars[::-1]


class DemoSource:
    def __init__(self):
        self.step = 0

    def quotes(self, symbols=STOCKS):
        self.step += 1
        result = []
        for i, symbol in enumerate(symbols):
            prev, today = daily(symbol)[-2:]
            latest = today.price + 0.22 * sin(self.step / 4 + i)
            stamp = today.at + timedelta(minutes=exchange(symbol).sessions[-1][1]-1, seconds=min(59, self.step))
            result.append(Quote(symbol, stamp, latest, prev.price, prev.price * 1.002,
                                max(today.price, prev.price) * 1.007,
                                min(today.price, prev.price) * 0.994, today.volume))
        return result

    def history(self, symbol, span):
        minutes = span.interval
        days = daily(symbol)
        if not minutes:
            return days
        bars = []
        timeline = [n for start, end in exchange(symbol).sessions for n in range(start, end)]
        count = len(timeline) // minutes
        for i in range(-1 - span.limit // count, 0):
            day, opening = days[i], days[i-1].price * 1.002
            rng = Random(f"{symbol}{day.at.date()}")
            values = [0.0]
            for j in range(len(timeline)-1):
                values.append(values[-1] + rng.gauss(0, 0.00085))
            for offset in range(0, len(timeline), minutes):
                end = offset + minutes - 1
                t = end / (len(timeline)-1)
                noise = (values[end] - t * values[-1]) * day.price
                price = opening + t * (day.price - opening) + noise
                if i == -1:
                    price = min(max(price, min(opening, day.price) * 0.995),
                                max(opening, day.price) * 1.005)
                stamp = day.at + timedelta(minutes=timeline[offset])
                bars.append(Bar(stamp, price, day.volume * rng.uniform(0.3, 1.7) / count))
        return bars[-span.limit:]


def demo_positions(paper):
    from decimal import Decimal
    from positions import Holding

    if paper:
        return []
    rows = []
    for code, qty, cost in [("MSFT", "12.5", "367.4"), ("AMD", "40", "112"), ("00700", "100", "115")]:
        quantity, average = Decimal(qty), Decimal(cost)
        prev, current = daily(code)[-2:]
        price = Decimal(str(round(current.price, 2)))
        rows.append(Holding("演示实盘", code, quantity, average, quantity, price=price,
                            value=price * quantity, today=(price - Decimal(str(prev.price))) * quantity,
                            pnl=(price - average) * quantity))
    return rows
