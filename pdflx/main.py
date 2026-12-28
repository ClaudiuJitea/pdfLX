import logging
import os
import sys

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Gio, GLib, Adw

from . import constants, desktop, theme
from .i18n import _, get_setting


class PdfEditorApplication(Adw.Application):
    """The main GTK4/libadwaita application class for the PDF Editor."""

    def __init__(self):
        """Initialise application and basic menu actions."""
        super().__init__(application_id=constants.APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_OPEN | Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.window = None
        self.set_option_context_parameter_string(_('cli_files'))
        self.set_option_context_summary(_('cli_summary'))
        for name, short, kind, help_text, value in (
                ('version', 'v', GLib.OptionArg.NONE, 'cli_version', None),
                # Text, because GLib drops the integer 0 instead of reporting it.
                ('page', 'p', GLib.OptionArg.STRING, 'cli_page', _('cli_page_value')),
                ('new', 'n', GLib.OptionArg.NONE, 'cli_new', None)):
            self.add_main_option(name, ord(short), GLib.OptionFlags.NONE, kind, _(help_text), value)

        quit_action = Gio.SimpleAction.new('quit', None)
        quit_action.connect('activate', self.on_quit)
        self.add_action(quit_action)
        self.set_accels_for_action('app.quit', ['<Control>q'])

    def do_startup(self):
        Adw.Application.do_startup(self)
        theme.apply_color_scheme()
        desktop.update_pinned_launcher()

    def do_activate(self):
        """Activate the main application window."""
        if not self.window:
            from .window import PdfEditorWindow
            self.window = PdfEditorWindow(application=self)
            desktop.restore_window(self.window)
        self.window.present()

    def do_window_removed(self, window):
        Adw.Application.do_window_removed(self, window)
        if window is self.window:
            self.window = None

    def do_handle_local_options(self, options):
        if options.contains('version'):
            print(f'{constants.APP_NAME} {constants.APP_VERSION}')
            return 0
        page = options.lookup_value('page', None)
        if page is not None and not (page.get_string().isdecimal() and int(page.get_string()) > 0):
            print(_('cli_page_invalid'), file=sys.stderr)
            return 2
        return -1

    def do_command_line(self, command_line):
        """Open the files given on the command line, also when pdfLX is already running."""
        options = command_line.get_options_dict()
        files = [command_line.create_file_for_arg(argument) for argument in command_line.get_arguments()[1:]]
        page = options.lookup_value('page', None)
        starting = self.window is None
        self.open_files(files, int(page.get_string()) - 1 if page is not None else None)
        if options.contains('new'):
            GLib.idle_add(self.window.on_new_clicked)
        elif starting and not files and get_setting('restore_tabs', True):
            GLib.idle_add(self.window.restore_tabs)
        return 0

    def do_open(self, files, n_files, hint):
        """Handle files passed by the file manager."""
        self.open_files(files)

    def open_files(self, files, page=None):
        self.activate()
        paths = [item.get_path() for item in files]
        if not all(paths):
            from .ui_components import show_error_dialog
            show_error_dialog(self.window, _('err_not_local'), _('doc_load_failed'))
        paths = [path for path in paths if path]
        if paths:
            GLib.idle_add(self.window.open_paths, paths, page)

    def on_quit(self, action, param):
        """Close every window; unsaved changes are asked about and can stop this."""
        main_window = self.window
        if main_window is not None:
            if main_window.get_visible_dialog() is not None:
                main_window.close()  # while a dialog is open this closes only the dialog
            main_window.close()
            if self.window is not None:
                return
        self.quit()


def main():
    """Run the Adw application."""
    # PDFLX_DEBUG=1 enables diagnostic logging; the default stays quiet.
    logging.basicConfig(level=logging.DEBUG if os.environ.get("PDFLX_DEBUG") else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("pyhanko").setLevel(logging.ERROR)

    GLib.set_prgname("pdflx")
    GLib.set_application_name("pdfLX")
    Gtk.Window.set_default_icon_name(constants.APP_ICON)
    app = PdfEditorApplication()
    return app.run(sys.argv)
