"""Widget colors for platforms that cannot apply a requested Qt color scheme."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette


COLOR_SCHEMES = {
    "system": Qt.ColorScheme.Unknown,
    "light": Qt.ColorScheme.Light,
    "dark": Qt.ColorScheme.Dark,
}


def theme_palette(scheme: Qt.ColorScheme) -> QPalette:
    dark = scheme == Qt.ColorScheme.Dark
    role = QPalette.ColorRole
    window = "#25282d" if dark else "#f4f5f7"
    text = "#f1f3f6" if dark else "#20242a"
    muted = "#a3acb9" if dark else "#596371"
    highlight = "#315b98" if dark else "#28569b"
    palette = QPalette(QColor(window))
    colors = {
        role.Window: window,
        role.WindowText: text,
        role.Base: "#191c21" if dark else "#ffffff",
        role.AlternateBase: "#22262c" if dark else "#edf0f4",
        role.Text: text,
        role.Button: "#343941" if dark else "#e6e9ee",
        role.ButtonText: text,
        role.Highlight: highlight,
        role.HighlightedText: "#ffffff",
        role.Accent: highlight,
        role.ToolTipBase: "#343941" if dark else "#fff8df",
        role.ToolTipText: text,
        role.PlaceholderText: muted,
        role.Link: "#9bc5ff" if dark else "#174c94",
        role.LinkVisited: "#d0adfa" if dark else "#654192",
    }
    for color_role, color in colors.items():
        palette.setColor(color_role, QColor(color))
    for color_role in (role.WindowText, role.Text, role.ButtonText, role.PlaceholderText):
        palette.setColor(QPalette.ColorGroup.Disabled, color_role, QColor(muted))
    return palette
