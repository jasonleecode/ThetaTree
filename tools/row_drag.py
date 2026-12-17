"""Reorder existing quote buttons without interrupting their live updates."""
from PyQt6.QtCore import QEvent, QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QToolTip

from style import BLUE, font


class RowDrag(QObject):
    moved = pyqtSignal(str, int)

    def __init__(self, listing):
        super().__init__(listing)
        self.listing = listing
        self.viewport = listing.scroll.viewport()
        self.row = None
        self.active = False
        self.timer = QTimer(self)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self.scroll_step)
        self.line = QFrame(self.viewport)
        self.line.setStyleSheet(f"background: {BLUE}; border-radius: 1px;")
        self.badge = QLabel(self.viewport)
        self.badge.setFont(font(13, True))
        self.badge.setStyleSheet(f"background: {BLUE}; color: white; padding: 5px 10px; border-radius: 6px;")
        for overlay in (self.line, self.badge):
            overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            overlay.hide()

    def eventFilter(self, row, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.row = row
            self.start = event.globalPosition().toPoint()
        elif row is self.row:
            if kind == QEvent.Type.MouseMove and event.buttons() & Qt.MouseButton.LeftButton:
                point = event.globalPosition().toPoint()
                if not self.active:
                    if (point - self.start).manhattanLength() < QApplication.startDragDistance():
                        return False
                    self.active = True
                    row.setDown(False)
                    row.setCursor(Qt.CursorShape.ClosedHandCursor)
                    QToolTip.hideText()
                    self.badge.setText(row.symbol)
                    self.badge.adjustSize()
                    self.timer.start()
                self.position = self.viewport.mapFromGlobal(point)
                self.indicate()
                return True
            if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                if not self.active:
                    self.row = None
                    return False
                self.position = self.viewport.mapFromGlobal(event.globalPosition().toPoint())
                target = self.indicate()
                self.cancel()
                if target is not None:
                    self.moved.emit(row.symbol, target)
                return True
            if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape and self.active:
                self.cancel()
                return True
            if kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate):
                self.cancel()
        return False

    def cancel(self):
        self.timer.stop()
        self.line.hide()
        self.badge.hide()
        if self.row:
            self.row.setDown(False)
            self.row.setCursor(Qt.CursorShape.PointingHandCursor)
        self.row = None
        self.active = False

    def scroll_step(self):
        if not self.viewport.rect().adjusted(0, -32, 0, 32).contains(self.position):
            return
        y = self.position.y()
        bottom = self.viewport.height() - 30
        step = min(0, y - 30) + max(0, y - bottom)
        if step:
            bar = self.listing.scroll.verticalScrollBar()
            bar.setValue(bar.value() + max(-20, min(20, step)))
            self.indicate()

    def indicate(self):
        """Convert a gap between rows to a final index, excluding the source."""
        view = self.viewport
        if not view.rect().adjusted(0, -32, 0, 32).contains(self.position):
            self.line.hide()
            self.badge.hide()
            return None
        rows = list(self.listing.rows.values())
        old = rows.index(self.row)
        y = self.listing.scroll.widget().mapFrom(view, self.position).y()
        gap = next((i for i, r in enumerate(rows)
                    if y < r.geometry().center().y() + (i < old)), len(rows))
        boundary = sum(r.pinned for r in rows)
        gap = min(gap, boundary) if self.row.pinned else max(gap, boundary)
        edge = rows[gap].y() if gap < len(rows) else rows[-1].geometry().bottom() + 1
        edge += self.listing.scroll.widget().y()
        self.line.setGeometry(3, max(0, min(edge - 1, view.height() - 3)), view.width() - 6, 3)
        x = min(self.position.x() + 12, view.width() - self.badge.width() - 4)
        top = max(2, min(self.position.y() - 34, view.height() - self.badge.height() - 2))
        self.badge.move(x, top)
        for overlay in (self.line, self.badge):
            overlay.show()
            overlay.raise_()
        index = gap - int(gap > old)
        return index if old != index else None
