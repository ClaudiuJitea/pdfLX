"""Integration with the desktop: file manager, recent files, logout, and window state."""
import logging
import os

from gi.repository import Gio, GLib, Gtk

from . import constants
from .i18n import _, get_setting, set_setting

logger = logging.getLogger(__name__)

DESKTOP_ID = f'{constants.APP_ID}.desktop'
OLD_DESKTOP_ID = 'pdflx.desktop'


def is_real_app(window):
    """False for windows created by the tests, which must not touch the user's desktop."""
    app = window.get_application()
    return app is not None and app.get_application_id() == constants.APP_ID


def show_in_folder(window, path):
    """Reveal a file in the file manager."""
    launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(path))

    def finished(source, result):
        try:
            source.open_containing_folder_finish(result)
        except GLib.Error as error:
            if not error.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                from .dialogs import toast
                toast(window, _('show_in_folder_failed', error.message))
    launcher.open_containing_folder(window, None, finished)


def saved_toast(window, text, path):
    """Confirm that a file was written and offer to reveal it."""
    from .dialogs import toast
    toast(window, text, timeout=6, button_label=_('show_in_folder_short'),
          callback=lambda: show_in_folder(window, path))


def start_folder(window):
    """Folder where file dialogs should open: next to the document, else the last one used."""
    current = getattr(window, 'current_file_path', None)
    for folder in (os.path.dirname(current) if isinstance(current, str) else None, get_setting('last_folder')):
        if folder and isinstance(folder, str) and os.path.isdir(folder):
            return Gio.File.new_for_path(folder)
    return None


def remember_folder(path):
    if path:
        set_setting('last_folder', os.path.dirname(os.path.abspath(path)))


def add_to_desktop_recents(window, path):
    if is_real_app(window):
        Gtk.RecentManager.get_default().add_item(Gio.File.new_for_path(path).get_uri())


def renamed_pins(pinned):
    """Pinned launchers with the name used until 0.5.0 replaced, or None when nothing changes."""
    if OLD_DESKTOP_ID not in pinned:
        return None
    renamed = [DESKTOP_ID if name == OLD_DESKTOP_ID else name for name in pinned]
    return list(dict.fromkeys(renamed))


def update_pinned_launcher():
    """Keep pdfLX pinned in the GNOME dash after its launcher was renamed; other pins are left alone."""
    source = Gio.SettingsSchemaSource.get_default()
    schema = source.lookup('org.gnome.shell', True) if source else None
    installed = any(os.path.isfile(os.path.join(folder, 'applications', DESKTOP_ID))
                    for folder in (GLib.get_user_data_dir(), *GLib.get_system_data_dirs()))
    if schema is None or not schema.has_key('favorite-apps') or not installed:
        return
    settings = Gio.Settings.new_full(schema, None, None)
    pins = renamed_pins(settings.get_strv('favorite-apps'))
    if pins is not None:
        settings.set_strv('favorite-apps', pins)


class LogoutGuard:
    """Ask the session manager to warn before logging out with unsaved changes."""

    def __init__(self, window):
        self.window = window
        self.cookie = 0

    def sync(self):
        if not is_real_app(self.window):
            return
        unsaved = any(s.doc is not None and s.is_modified for s in self.window.sessions)
        app = self.window.get_application()
        if unsaved and not self.cookie:
            self.cookie = app.inhibit(self.window, Gtk.ApplicationInhibitFlags.LOGOUT, _('logout_unsaved'))
        elif not unsaved and self.cookie:
            app.uninhibit(self.cookie)
            self.cookie = 0


def restore_window(window):
    """Apply the size and layout the window had last time; the first run is maximized."""
    state = get_setting('window_state', {})
    if not isinstance(state, dict):
        state = {}
    try:
        width, height = int(state.get('width', 1200)), int(state.get('height', 800))
        sidebar = int(state.get('sidebar_width', 0))
    except (TypeError, ValueError):
        width, height, sidebar = 1200, 800, 0
    window.set_default_size(max(640, width), max(480, height))
    if sidebar:
        window.paned.set_position(max(172, min(480, sidebar)))
    if state.get('sidebar', True) is False:
        window.set_sidebar_visible(False)
    if state.get('maximized', True):
        window.maximize()


def remember_window(window):
    # The default size tracks the unmaximized size, which is what should come back.
    width, height = window.get_default_size()
    set_setting('window_state', {
        'width': width, 'height': height, 'maximized': window.is_maximized() or window.is_fullscreen(),
        'sidebar': window.sidebar_box.get_visible(), 'sidebar_width': window.paned.get_position()})
