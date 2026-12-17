"""Resizable price and volume plot using the same bar index for both axes."""
from math import ceil, floor, log10

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from market import MARKETS, RANGES
from style import BLUE, CENTER, FAINT, INK, LEFT, MUTED, RIGHT, box, line, number, text, volume


def price_grid(prices, height):
    low, high = min(prices), max(prices)
    margin = max((high - low) * 0.12, high * 0.0005, 0.02)
    bottom, top = low - margin, high + margin
    rough = (top - bottom) / min(6, max(3, height / 56))
    unit = 10 ** floor(log10(rough))
    step = next(m * unit for m in (1, 2, 2.5, 5, 10) if m * unit >= rough)
    ticks = [i * step for i in range(ceil(bottom / step), floor(top / step) + 1)]
    return bottom, top, ticks


class Chart(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(390, 235)
        self.setMouseTracking(True)
        self.bars = []
        self.span = RANGES[2]
        self.hover = None
        self.message = "正在连接老虎行情…"

    def display(self, bars, span, message):
        if span != self.span or not bars:
            self.hover = None
        self.bars, self.span, self.message = bars, span, message
        self.update()

    def mouseMoveEvent(self, event):
        if self.bars:
            self.hover = event.position()
            self.update()

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        if not self.bars:
            text(p, (0, 0, w, h), self.message, 14, MUTED, align=CENTER)
            return

        left, right = 5, w - 84
        top, foot = 15, h - 35
        base = foot - max(44, int(h * 0.17)) - 32
        vtop = base + 32
        prices = [b.price for b in self.bars]
        low, high, ticks = price_grid(prices, base - top)
        dx = (right - left) / max(1, len(prices) - 1)

        def x(i):
            return left + i * dx if len(prices) > 1 else (left + right) / 2

        def y(value):
            return top + (base - top) * (high - value) / (high - low)

        last_y = y(prices[-1])
        for tick in ticks:
            line(p, left, y(tick), right, y(tick), "#e5ebf3", 1, True)
            if abs(last_y - y(tick)) > 22:
                text(p, (right + 6, y(tick) - 11, 66, 22), number(tick), 12, MUTED, align=RIGHT)

        path = QPainterPath(QPointF(x(0), y(prices[0])))
        for i, price in enumerate(prices[1:], 1):
            path.lineTo(x(i), y(price))
        area = QPainterPath(path)
        area.lineTo(x(len(prices) - 1), base)
        area.lineTo(x(0), base)
        area.closeSubpath()
        fill = QLinearGradient(0, top, 0, base)
        fill.setColorAt(0, QColor(56, 123, 255, 61))
        fill.setColorAt(1, QColor(56, 123, 255, 2))
        p.fillPath(area, fill)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(BLUE), 2.2, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)
        line(p, left, last_y, right + 7, last_y, "#779fee", 1, True)
        last_x = x(len(prices) - 1)
        box(p, (last_x - 7, last_y - 7, 14, 14), "#372563eb", 7)
        box(p, (last_x - 4, last_y - 4, 8, 8), BLUE, 4)
        box(p, (right + 9, last_y - 12, 68, 24), BLUE, 5)
        text(p, (right + 9, last_y - 12, 68, 24), number(prices[-1]), 12, "white", True, CENTER)

        max_volume = max((bar.volume or 0 for bar in self.bars), default=0)
        line(p, left, base + 4, right, base + 4, "#e6ebf2")
        text(p, (left, base + 6, 90, 22), "成交量", 12, MUTED)
        text(p, (right, vtop - 9, 72, 18), volume(max_volume or None), 11, FAINT, align=RIGHT)
        if max_volume:
            width = min(18, max(1, dx * 0.72))
            for i, bar in enumerate(self.bars):
                if bar.volume:
                    height = (foot - vtop) * bar.volume / max_volume
                    color = "#a8c3f6" if i == 0 or prices[i] >= prices[i - 1] else "#d1dbea"
                    p.fillRect(QRectF(x(i) - width / 2, foot - height, width, height), QColor(color))
        line(p, left, foot, right, foot, "#e6ebf2")
        self.draw_dates(p, x, right, foot)
        if self.hover and left - 4 <= self.hover.x() <= right + 4 and self.hover.y() <= foot:
            i = max(0, min(round((self.hover.x() - left) / dx), len(prices) - 1))
            self.draw_hover(p, i, x(i), y(prices[i]), top, right, foot)

    def draw_dates(self, p, x, right, foot):
        bars, span = self.bars, self.span
        fmt = "%H:%M" if span.days == 1 else "%m/%d"
        if span.months >= 12:
            fmt = "%Y/%m"
        count = min(7, max(3, int(right / 88)), len(bars))
        indexes = [round(i * (len(bars) - 1) / max(1, count - 1)) for i in range(count)]
        if span.days == 5:
            sessions = {}
            for i, bar in enumerate(bars):
                sessions.setdefault(bar.at.date(), i)
            indexes = list(sessions.values())
        prev_right = -1
        prev_label = None
        for i in indexes:
            label = bars[i].at.strftime(fmt)
            start = max(0, x(i) - 31)
            if label == prev_label or start < prev_right:
                continue
            text(p, (start, foot + 6, 62, 24), label, 12, MUTED, align=LEFT if not start else CENTER)
            prev_right, prev_label = start + 63, label

    def draw_hover(self, p, index, x, y, top, right, foot):
        bar = self.bars[index]
        line(p, x, top, x, foot, "#869bb9", 1, True)
        line(p, 5, y, right, y, "#869bb9", 1, True)
        box(p, (x - 6, y - 6, 12, 12), "#ffffff", 6)
        box(p, (x - 4, y - 4, 8, 8), BLUE, 4)
        width = 184
        left = x + 15 if x + 15 + width < right else max(0, x - 15 - width)
        y0 = min(max(y - 48, top), foot - 98)
        box(p, (left, y0, width, 92), INK, 8)
        info = next(m for m in MARKETS.values() if bar.at.tzinfo == m.zone)
        fmt = "%Y-%m-%d %H:%M" if self.span.interval else "%Y-%m-%d"
        text(p, (left + 13, y0 + 7, width - 26, 23), bar.at.strftime(fmt), 13, "#cfdbef")
        for i, (key, val) in enumerate((("价格", info.currency + " " + number(bar.price)), ("成交量", volume(bar.volume)))):
            rect = (left + 13, y0 + 32 + 24 * i, width - 26, 24)
            text(p, rect, key, 13, "#cfdbef")
            text(p, rect, val, 14, "#ffffff", True, RIGHT)
