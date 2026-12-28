"""The Preferences dialog. Every row writes its setting immediately."""
from gi.repository import Adw, Gtk

from . import session_memory, theme
from .dialogs import ComboRow
from .i18n import _, get_setting, set_setting

ZOOM_CHOICES = ('width', 'page', 'actual')
LAYOUT_CHOICES = ('page', 'continuous', 'spread', 'book')


def choice(key, allowed, default):
    """A stored choice, falling back when the file holds something unexpected."""
    value = get_setting(key, default)
    return value if value in allowed else default


def opening_options():
    """How documents are shown when they are opened."""
    return {'zoom': choice('open_zoom', ZOOM_CHOICES, 'width'),
            'layout': choice('open_layout', LAYOUT_CHOICES, 'page'),
            'resume': bool(get_setting('open_resume', True)),
            'edit': bool(get_setting('open_in_edit_mode', False))}


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, window):
        super().__init__(title=_('menu_preferences'), search_enabled=False, content_width=560)
        self.window = window
        page = Adw.PreferencesPage()
        self.add(page)

        appearance = Adw.PreferencesGroup(title=_('prefs_group_appearance'))
        self.scheme = self._combo(appearance, 'prefs_color_scheme', 'color_scheme', tuple(theme.COLOR_SCHEMES),
                                  'system', 'prefs_scheme_', on_change=theme.apply_color_scheme)
        page.add(appearance)

        opening = Adw.PreferencesGroup(title=_('prefs_group_opening'))
        self.zoom = self._combo(opening, 'prefs_open_zoom', 'open_zoom', ZOOM_CHOICES, 'width', 'prefs_zoom_')
        self.layout = self._combo(opening, 'menu_page_layout', 'open_layout', LAYOUT_CHOICES, 'page', 'layout_')
        self.restore = self._switch(opening, 'prefs_restore_tabs', 'restore_tabs', True)
        self.resume = self._switch(opening, 'prefs_resume', 'open_resume', True)
        self.edit = self._switch(opening, 'prefs_edit_mode', 'open_in_edit_mode', False)
        page.add(opening)

        safety = Adw.PreferencesGroup(title=_('prefs_group_safety'))
        self.confirm = self._switch(safety, 'prefs_confirm_delete', action='confirm_delete')
        self.scripts = self._switch(safety, 'prefs_form_scripts', action='form_scripts')
        self.autosave = self._switch(safety, 'prefs_autosave', 'autosave_recovery', True,
                                     on_change=self._autosave_changed)
        self.minutes = Adw.SpinRow.new_with_range(1, 60, 1)
        self.minutes.set_title(_('prefs_autosave_minutes'))
        self.minutes.set_value(self._minutes())
        self.minutes.set_sensitive(self.autosave.get_active())
        self.minutes.connect('notify::value', self._minutes_changed)
        safety.add(self.minutes)
        page.add(safety)

        history = Adw.PreferencesGroup(title=_('prefs_group_other'))
        ai = Adw.ActionRow(title=_('ai_settings'), subtitle=_('prefs_ai_hint'), activatable=True)
        ai.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
        ai.connect('activated', lambda _row: (self.close(), window.ai_bar.open_settings()))
        history.add(ai)
        self.clear = Adw.ActionRow(title=_('prefs_clear_history'), subtitle=_('prefs_clear_history_hint'))
        button = Gtk.Button(label=_('recent_clear'), valign=Gtk.Align.CENTER)
        button.connect('clicked', self._clear_history)
        self.clear.add_suffix(button)
        history.add(self.clear)
        page.add(history)

    def _combo(self, group, title, key, choices, default, prefix, on_change=None):
        row = ComboRow(_(title), [(name, _(prefix + name)) for name in choices], choice(key, choices, default))

        def changed(row, _pspec):
            set_setting(key, row.key)
            if on_change:
                on_change()
        row.connect('notify::selected', changed)
        group.add(row)
        return row

    def _switch(self, group, title, key=None, default=True, action=None, on_change=None):
        """A switch bound to a setting, or to a stateful window action that already stores one."""
        row = Adw.SwitchRow(title=_(title), subtitle=_(title + '_hint'))
        if action:
            row.set_action_name(f'win.{action}')
            target = self.window.lookup_action(action)
            row.set_active(target.get_state().get_boolean())
        else:
            row.set_active(bool(get_setting(key, default)))

            def changed(row, _pspec):
                set_setting(key, row.get_active())
                if on_change:
                    on_change()
            row.connect('notify::active', changed)
        group.add(row)
        return row

    @staticmethod
    def _minutes():
        try:
            return max(1, min(60, int(get_setting('autosave_minutes', session_memory.AUTOSAVE_MINUTES))))
        except (TypeError, ValueError):
            return session_memory.AUTOSAVE_MINUTES

    def _autosave_changed(self):
        self.minutes.set_sensitive(self.autosave.get_active())
        self.window.recovery.configure()

    def _minutes_changed(self, row, _pspec):
        set_setting('autosave_minutes', int(row.get_value()))
        self.window.recovery.configure()

    def _clear_history(self, button):
        self.window.clear_recent_files()
        button.set_sensitive(False)
        self.clear.set_subtitle(_('prefs_history_cleared'))
