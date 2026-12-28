"""Stylesheet, neutral light/dark palettes, and the colours of the document canvas.

The palettes only redefine libadwaita's named colours, so every widget keeps its
native look and the accent colour still comes from the desktop. They are left out
in high-contrast mode, where the system's own colours must win.
"""
from pathlib import Path

from gi.repository import Adw, Gdk, Gtk

from .i18n import get_setting

COLOR_SCHEMES = {'system': Adw.ColorScheme.DEFAULT, 'light': Adw.ColorScheme.FORCE_LIGHT,
                 'dark': Adw.ColorScheme.FORCE_DARK}

LIGHT = {
    'window_bg_color': '#fafafa', 'window_fg_color': '#27272a',
    'view_bg_color': '#ffffff', 'view_fg_color': '#27272a',
    'headerbar_bg_color': '#f4f4f5', 'headerbar_fg_color': '#27272a', 'headerbar_backdrop_color': '#fafafa',
    'sidebar_bg_color': '#f4f4f5', 'sidebar_fg_color': '#27272a',
    'card_bg_color': '#ffffff', 'card_fg_color': '#27272a',
    'dialog_bg_color': '#fafafa', 'dialog_fg_color': '#27272a',
    'popover_bg_color': '#ffffff', 'popover_fg_color': '#27272a',
    'pdflx_canvas_color': '#d4d4d8',
}
DARK = {
    'window_bg_color': '#1f1f22', 'window_fg_color': '#f4f4f5',
    'view_bg_color': '#18181b', 'view_fg_color': '#f4f4f5',
    'headerbar_bg_color': '#27272a', 'headerbar_fg_color': '#f4f4f5', 'headerbar_backdrop_color': '#1f1f22',
    'sidebar_bg_color': '#27272a', 'sidebar_fg_color': '#f4f4f5',
    'card_bg_color': 'rgba(255, 255, 255, 0.06)', 'card_fg_color': '#f4f4f5',
    'dialog_bg_color': '#27272a', 'dialog_fg_color': '#f4f4f5',
    'popover_bg_color': '#2f2f33', 'popover_fg_color': '#f4f4f5',
    'pdflx_canvas_color': '#111113',
}
HIGH_CONTRAST = {'pdflx_canvas_color': '#525252'}

_palette_provider = None


def palette():
    manager = Adw.StyleManager.get_default()
    if manager.get_high_contrast():
        return HIGH_CONTRAST
    return DARK if manager.get_dark() else LIGHT


def canvas_rgb():
    """Colour around the pages, as cairo components."""
    value = palette()['pdflx_canvas_color']
    return tuple(int(value[index:index + 2], 16) / 255 for index in (1, 3, 5))


def draw_page_shadow(cr, x, y, width, height):
    """A soft edge that separates the page from the canvas in both themes."""
    for spread, alpha in ((5, .04), (3, .06), (1, .12)):
        cr.set_source_rgba(0, 0, 0, alpha)
        cr.rectangle(x - spread, y - spread + 1, width + 2 * spread, height + 2 * spread)
        cr.fill()


def _refresh(*_args):
    _palette_provider.load_from_data(
        ''.join(f'@define-color {name} {value};\n' for name, value in palette().items()).encode())


def install():
    """Load the stylesheet and palette once, and follow theme changes."""
    global _palette_provider
    if _palette_provider is not None:
        return
    display = Gdk.Display.get_default()
    _palette_provider = Gtk.CssProvider()
    _refresh()
    stylesheet = Gtk.CssProvider()
    stylesheet.load_from_path(str(Path(__file__).with_name('style.css')))
    for provider in (_palette_provider, stylesheet):
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    manager = Adw.StyleManager.get_default()
    manager.connect('notify::dark', _refresh)
    manager.connect('notify::high-contrast', _refresh)


def apply_color_scheme():
    scheme = COLOR_SCHEMES.get(get_setting('color_scheme', 'system'), Adw.ColorScheme.DEFAULT)
    Adw.StyleManager.get_default().set_color_scheme(scheme)
