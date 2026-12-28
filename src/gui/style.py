"""Icons, colors and small widgets that every page shares.

The rest of the look is the one of the system, light or dark. The colors are
calculated again if it changes while the window is open.
"""
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QStyle,
                               QStyleOptionButton, QStylePainter, QVBoxLayout,
                               QWidget)

ICONS = Path(__file__).parent / "icons"     # From Lucide. See its LICENSE
ICON_SIZES = (16, 20, 32, 40, 64, 96)
READABLE = 4.5      # Minimum contrast of a text, from WCAG 2 AA

RED = QColor("#d32f2f")
GREEN = QColor("#2e7d32")

### Colors
def contrast(one, other):
    """Contrast between two colors, from 1 to 21, as WCAG defines it."""
    def luminance(color):
        parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
                 for c in color.getRgbF()[:3]]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    light, dark = sorted((luminance(one), luminance(other)), reverse=True)
    return (light + 0.05) / (dark + 0.05)

def mix(one, other, amount):
    """Returns the first color with some of the second one, from 0 to 1."""
    return QColor.fromRgbF(*(a + (b - a) * amount for a, b in zip(
        one.getRgbF()[:3], other.getRgbF()[:3])))

def readable(color, background):
    """Returns the color, changed only as much as needed to be read."""
    target = max((QColor("black"), QColor("white")),
                 key=lambda c: contrast(c, background))
    for step in range(21):
        changed = mix(color, target, step / 20)
        if contrast(changed, background) >= READABLE:
            break
    return changed

def on_window(color):
    """The color for a text or an icon over the window."""
    return readable(color, QApplication.palette().window().color())

### Icons
def icon(name, color=None):
    """
    Args:
        name: One of the files in ICONS.
        color: By default, the one of the texts.
    """
    palette = QApplication.palette()
    svg = (ICONS / f"{name}.svg").read_text()
    result = QIcon()
    for mode, tint in ((QIcon.Mode.Normal, color or palette.windowText().color()),
                       (QIcon.Mode.Selected, palette.highlightedText().color())):
        renderer = QSvgRenderer(QByteArray(
            svg.replace("currentColor", tint.name()).encode()))
        for size in ICON_SIZES:
            image = QPixmap(size, size)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            renderer.render(painter)
            painter.end()
            result.addPixmap(image, mode)
    return result

### Widgets
def plain_label(text=""):
    """Label that never interprets its text as HTML."""
    label = QLabel(text, wordWrap=True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label

def heading(text="", size=1.6):
    """
    Args:
        size: How many times larger than the rest of the texts.
    """
    label = plain_label(text)
    font = label.font()
    font.setPointSizeF(font.pointSizeF() * size)
    font.setBold(True)
    label.setFont(font)
    return label

class _Themed:
    """Mixin for the widgets with their own colors or icons."""

    _painting = False

    def _paint(self):
        raise NotImplementedError

    def repaint_theme(self):
        if not self._painting:      # Changing the colors also causes the event
            self._painting = True
            try:
                self._paint()
            finally:
                self._painting = False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self.repaint_theme()

class Button(_Themed, QPushButton):
    """
    Args:
        icon_name: See icon.
        look: "primary" for the main action, "danger" for what cannot be
            undone, or None.
    """

    def __init__(self, text="", icon_name=None, look=None, parent=None, **options):
        super().__init__(text, parent, **options)
        self._icon_name = icon_name
        self._look = look
        self.repaint_theme()

    def set_icon_name(self, name):
        self._icon_name = name
        self.repaint_theme()

    def _paint(self):
        color = None
        if self._look == "primary":
            color = QColor("white")
            self._accent = QApplication.palette().accent().color()
            while contrast(self._accent, color) < READABLE:
                self._accent = mix(self._accent, QColor("black"), 0.05)
        elif self._look == "danger":
            color = readable(RED, QApplication.palette().button().color())
        if color:       # Disabled buttons keep the usual gray
            palette = QPalette()    # The rest of the colors follow the system
            for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
                palette.setColor(group, QPalette.ColorRole.ButtonText, color)
            self.setPalette(palette)
        if self._icon_name:
            self.setIcon(icon(self._icon_name, color))

    def paintEvent(self, event):
        if self._look != "primary" or not self.isEnabled():
            super().paintEvent(event)
            return
        # The system draws the buttons lighter than their color, so the text
        # would be hard to read. A style sheet would not follow the system
        option = QStyleOptionButton()
        self.initStyleOption(option)
        dark = 0.25 if self.isDown() else 0.12 if self.underMouse() else 0
        painter = QStylePainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(self.palette().windowText().color() if self.hasFocus()
                       else mix(self._accent, QColor("black"), 0.25))
        painter.setBrush(mix(self._accent, QColor("black"), dark))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                                3, 3)
        painter.drawControl(QStyle.ControlElement.CE_PushButtonLabel, option)
        painter.end()

class IconLabel(_Themed, QLabel):
    """
    Args:
        color: See icon. It is adjusted to be seen over the window.
    """

    def __init__(self, name, size=18, color=None, parent=None):
        super().__init__(parent)
        self._size = size
        self.show_icon(name, color)

    def show_icon(self, name, color=None):
        self.name, self._color = name, color
        self.repaint_theme()

    def _paint(self):
        color = on_window(self._color) if self._color else None
        self.setPixmap(icon(self.name, color).pixmap(
            QSize(self._size, self._size), self.devicePixelRatioF()))

class Banner(_Themed, QFrame):
    """Message inside a page or a dialog. It is hidden while it is empty."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_error = False
        self._icon = IconLabel("info")
        self._label = plain_label()
        self._label.setSizePolicy(QSizePolicy.Policy.Expanding,
                                  QSizePolicy.Policy.Preferred)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 10, 8)
        row.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self._label, 1)
        self.setAutoFillBackground(True)
        self.show_text("")

    def text(self):
        return self._label.text()

    def show_text(self, text, error=False):
        self.is_error = error
        self._label.setText(text)
        self._icon.show_icon("circle-x" if error else "info", RED if error else None)
        self.repaint_theme()
        self.setVisible(bool(text))

    def _paint(self):
        system = QApplication.palette()
        tint = RED if self.is_error else system.accent().color()
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window,
                         mix(system.window().color(), tint, 0.15))
        self.setPalette(palette)

class Rule(QWidget):
    """A requirement, and whether what is being written meets it."""

    STATES = {None: ("circle", None, ""), True: ("circle-check", GREEN, "met"),
              False: ("circle-x", RED, "not met")}

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self._icon = IconLabel("circle", 16)
        self._label = plain_label(text)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self._label, 1)
        self.set_met(None)

    def set_met(self, met):
        """
        Args:
            met: None if nothing has been written yet.
        """
        self.met = met
        name, color, state = self.STATES[met]
        self._icon.show_icon(name, color)
        text = self._label.text()
        self._label.setAccessibleName(f"{text}: {state}" if state else text)

class EmptyState(QWidget):
    """What is shown instead of an empty list: a text and what to do next."""

    def __init__(self, icon_name, text, button=None, parent=None):
        super().__init__(parent)
        self.label = plain_label(text)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image = IconLabel(icon_name, 40)
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column = QVBoxLayout(self)
        column.setSpacing(12)
        column.addStretch()
        column.addWidget(image)
        column.addWidget(self.label)
        if button:
            column.addWidget(button, 0, Qt.AlignmentFlag.AlignCenter)
        column.addStretch()
