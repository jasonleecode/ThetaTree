"""Shared visual primitives for the quote list and the price chart."""
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

INK = "#15233c"
MUTED = "#65768f"
FAINT = "#8493a9"
BORDER = "#e1e7f0"
BLUE = "#2563eb"
UP = "#d43e52"
DOWN = "#008564"
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
CENTER = Qt.AlignmentFlag.AlignCenter


def font(px, bold=False):
    f = QFont()
    f.setFamilies(["Arial", "Noto Sans CJK SC", "Microsoft YaHei", "PingFang SC", "sans-serif"])
    f.setPixelSize(px)
    if bold:
        f.setWeight(QFont.Weight.Bold)
    return f


def text(p, rect, value, size=13, color=INK, bold=False, align=LEFT):
    p.setPen(QColor(color))
    p.setFont(font(size, bold))
    p.drawText(QRectF(*rect), align, value)


def box(p, rect, color, radius=0):
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(*rect), radius, radius)


def line(p, x1, y1, x2, y2, color, width=1, dashed=False):
    pen = QPen(QColor(color), width)
    if dashed:
        pen.setDashPattern([4, 4])
    p.setPen(pen)
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def tone(n):
    return UP if n and n > 0 else DOWN if n and n < 0 else MUTED


def number(value):
    return f"{value:,.2f}" if value is not None else "—"


def pct(value):
    return f"{value:+.2f}%" if value is not None else "—"


def volume(value):
    if value is None:
        return "—"
    if value >= 1e8:
        return f"{value / 1e8:.2f} 亿"
    if value >= 1e4:
        return f"{value / 1e4:.2f} 万"
    return f"{value:,.0f}"


def glyph(name, size=36):
    """Small, scalable identifiers, drawn locally without downloading icons."""
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 40, size / 40)
    if name == "app":
        box(p, (0, 0, 40, 40), "#2563eb", 11)
        for x, y, color in [(8, 22, "#9cc6ff"), (17, 15, "#ffffff"), (26, 8, "#54e7d1")]:
            box(p, (x, y, 6, 32 - y), color, 2)
    elif name == "refresh":
        pen = QPen(QColor("#f1f6ff"), 3.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(QRectF(6, 6, 28, 28), 38 * 16, 291 * 16)
        p.drawPolyline(QPolygonF([QPointF(33, 4), QPointF(33, 13), QPointF(24, 13)]))
    elif name == "MSFT":
        box(p, (0, 0, 40, 40), "#f0f4fa", 20)
        for idx, ink in enumerate(["#f65314", "#7cbb00", "#00a1f1", "#fbbc05"]):
            box(p, (9 + idx % 2 * 11.5, 9 + idx // 2 * 11.5, 10, 10), ink)
    elif name == "GOOGL":
        box(p, (0, 0, 40, 40), "#f0f4fa", 20)
        for start, length, color in [(43, 110, "#ea4335"), (153, 54, "#fbbc05"),
                                     (207, 100, "#34a853"), (307, 62, "#4285f4")]:
            p.setPen(QPen(QColor(color), 4.6))
            p.drawArc(QRectF(10.4, 10.4, 19.2, 19.2), start * 16, length * 16)
        box(p, (20, 18, 12, 4.4), "#4285f4")
    elif name == "META":
        box(p, (0, 0, 40, 40), "#e9f2ff", 20)
        path = QPainterPath(QPointF(20, 19))
        path.cubicTo(14, 8, 9, 14, 8, 23)
        path.cubicTo(8, 30, 14, 29, 20, 19)
        path.cubicTo(26, 8, 31, 14, 32, 23)
        path.cubicTo(32, 30, 26, 29, 20, 19)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#1176ee"), 3.5))
        p.drawPath(path)
    elif name == "AAPL":
        box(p, (0, 0, 40, 40), "#1e293b", 20)
        path = QPainterPath(QPointF(20, 14))
        path.cubicTo(8, 7, 6, 23, 15, 31)
        path.cubicTo(17, 33, 19, 29, 23, 31)
        path.cubicTo(26, 33, 29, 29, 30.5, 25)
        path.cubicTo(26, 23, 25, 18, 29.5, 15)
        path.cubicTo(27, 12, 24, 12, 20, 14)
        path.moveTo(20, 12)
        path.cubicTo(20, 9, 22, 7, 26, 6)
        path.cubicTo(26, 10, 23, 12, 20, 12)
        p.fillPath(path, QColor("white"))
    elif name == "AMZN":
        box(p, (0, 0, 40, 40), "#253044", 20)
        text(p, (0, -1, 40, 34), "a", 27, "#ffffff", True, CENTER)
        p.setPen(QPen(QColor("#ffac35"), 2.3))
        p.drawArc(QRectF(6, 14, 28, 17), 213 * 16, 115 * 16)
    elif name == "NVDA":
        box(p, (0, 0, 40, 40), "#eaf6db", 20)
        path = QPainterPath(QPointF(7, 20))
        path.quadTo(17, 7, 33, 19)
        path.quadTo(19, 35, 7, 20)
        path.moveTo(13, 22)
        path.quadTo(19, 11, 26, 21)
        p.setPen(QPen(QColor("#64a500"), 2.8))
        p.drawPath(path)
        box(p, (18, 18.5, 5, 5), "#64a500", 3)
    elif name == "TSLA":
        box(p, (0, 0, 40, 40), "#e52a3e", 20)
        path = QPainterPath(QPointF(8, 14))
        path.quadTo(20, 10, 32, 14)
        for xy in [(29, 18), (23, 16), (20, 33), (17, 16), (11, 18)]:
            path.lineTo(*xy)
        p.fillPath(path, QColor("white"))
        p.setPen(QPen(QColor("white"), 2))
        p.drawArc(QRectF(2, 9, 36, 16), 47 * 16, 86 * 16)
    elif name == "TQQQ":
        box(p, (0, 0, 40, 40), "#5146ba", 20)
        text(p, (0, 0, 40, 40), "3×", 20, "white", True, CENTER)
    else:
        colors = ("#116a91", "#6851b9", "#c36426", "#1c6a6d", "#3864a3")
        box(p, (0, 0, 40, 40), colors[sum(map(ord, name)) % len(colors)], 20)
        text(p, (0, 0, 40, 40), name[:1], 20, "white", True, CENTER)
    p.end()
    return pix
