"""Colours, type and button styles.

Sized for the Pi's screen: 1024x600 over about 152x86 mm, so 6.7 px is 1 mm. Buttons are at least 62 px (9 mm).
Text read up close is at least 22 px; what matters from a metre away is 40 px or more.
"""
from pathlib import Path

from PyQt5.QtGui import QColor, QFont, QFontDatabase

CHROME = "#D5DCDF"        # the machine around the display
CARD = "#F3F6F6"
INK = "#14222C"
SOFT = "#475965"          # secondary text on CARD or CHROME
EDGE = "#B4C0C6"
GLASS = "#0F1B24"         # the reading window
GLASS_SOFT = "#A3B6C1"
GLASS_LINE = "#2C3F4C"
TRACE = "#8FD3F0"
ACTION = "#0B5796"
ACTION_DOWN = "#073E6D"
AMBER = "#F6B40E"
RED = "#BE2217"
GREEN = "#1C7A4C"
GREEN_LIGHT = "#6FD3A0"
SIM = "#6A3BA3"

GAP = 16
_family = "Sans"


def load_fonts():
    global _family
    for path in sorted((Path(__file__).parent / "fonts").glob("*.ttf")):
        number = QFontDatabase.addApplicationFont(str(path))
        if number >= 0:
            _family = QFontDatabase.applicationFontFamilies(number)[0]


def font(px, strong=False):
    f = QFont(_family)
    f.setPixelSize(int(px))
    f.setWeight(QFont.DemiBold if strong else QFont.Medium)
    return f


def color(name, alpha=255):
    c = QColor(name)
    c.setAlpha(alpha)
    return c


def button_css(back, text, down, edge=None, radius=10):
    border = f"2px solid {edge}" if edge else "none"
    return f"""
      QPushButton {{ background: {back}; color: {text}; border: {border}; border-radius: {radius}px;
                     padding: 0 12px; }}
      QPushButton:pressed {{ background: {down}; }}
      QPushButton:disabled {{ background: #C3CDD2; color: #63747F; border: none; }}"""


def styles():
    return {
        "primary": (ACTION, "white", ACTION_DOWN, None),
        "plain": (CARD, INK, "#DCE4E7", "#8496A1"),
        "danger": (RED, "white", "#8E150D", None),
        "glass": ("white", INK, "#D5DCDF", None),
        "key": ("white", INK, "#C9D5DB", EDGE),
    }
