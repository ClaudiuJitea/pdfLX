"""Moving around a document: zoom menu, go to page, and reading keys."""
from gi.repository import Gdk, Gio, GLib, Gtk

from . import pdf_handler
from .i18n import _

ZOOM_LEVELS = (50, 75, 100, 125, 150, 200, 400)
FIT_MODES = ('width', 'page')
PAGE_KEYS = {Gdk.KEY_Page_Down: 1, Gdk.KEY_KP_Page_Down: 1, Gdk.KEY_Page_Up: -1, Gdk.KEY_KP_Page_Up: -1}
HOME_KEYS = (Gdk.KEY_Home, Gdk.KEY_KP_Home)
END_KEYS = (Gdk.KEY_End, Gdk.KEY_KP_End)
SPACE_KEYS = (Gdk.KEY_space, Gdk.KEY_KP_Space)


def fit_zoom(session, width, height, margin=32, gap=20):
    """Zoom that fits the current page (or pair of pages) into the given canvas size."""
    page = session.doc[session.current_page_index].rect
    columns = 2 if session.scroll_mode in ('spread', 'book') and session.doc.page_count > 1 else 1
    across = (width - margin - gap * (columns - 1)) / (page.width * columns)
    if session.fit_mode == 'page':
        return min(across, (height - margin) / page.height)
    return across


class Navigation:
    def __init__(self, window):
        self.window = window
        self._build_zoom_menu()
        self._build_page_popover()
        self._add_actions()
        keys = Gtk.EventControllerKey()
        # Capture: the scrolled window would otherwise swallow Page Down at the page's end.
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', lambda _c, keyval, _code, state: self.handle_key(keyval, state, canvas=True))
        window.pdf_scroll.add_controller(keys)

    # -- actions -------------------------------------------------------------
    def _add_actions(self):
        w = self.window
        self.actions = []

        def add(name, handler, accels=(), parameter=None):
            action = Gio.SimpleAction.new(name, GLib.VariantType.new(parameter) if parameter else None)
            action.connect('activate', lambda _action, value: handler(value) if parameter else handler())
            w.add_action(action)
            self.actions.append(action)
            app = w.get_application()
            if app and accels:
                app.set_accels_for_action(f'win.{name}', list(accels))
        add('zoom_in', w.on_zoom_in, ('<Control>plus', '<Control>equal', '<Control>KP_Add'))
        add('zoom_out', w.on_zoom_out, ('<Control>minus', '<Control>KP_Subtract'))
        add('zoom_reset', lambda: w._set_zoom(1.0), ('<Control>0', '<Control>KP_0'))
        add('zoom_fit_page', lambda: self.fit('page'), ('<Control>1', '<Control>KP_1'))
        add('zoom_fit_width', lambda: self.fit('width'), ('<Control>2', '<Control>KP_2'))
        add('zoom_percent', lambda value: w._set_zoom(value.get_int32() / 100), parameter='i')
        add('go_to_page', self.ask_page, ('<Control>g',))
        add('search_next', lambda: w._step_search(1), ('F3',))
        add('search_previous', lambda: w._step_search(-1), ('<Shift>F3',))

    def update_state(self):
        enabled = bool(self.window.doc and self.window.doc.page_count)
        for action in self.actions:
            action.set_enabled(enabled)
        self.zoom_button.set_sensitive(enabled)
        self.page_button.set_sensitive(enabled)

    # -- zoom ----------------------------------------------------------------
    def _build_zoom_menu(self):
        menu = Gio.Menu()
        fit = Gio.Menu()
        fit.append(_('zoom_fit_width'), 'win.zoom_fit_width')
        fit.append(_('zoom_fit_page'), 'win.zoom_fit_page')
        menu.append_section(None, fit)
        levels = Gio.Menu()
        for level in ZOOM_LEVELS:
            item = Gio.MenuItem.new(f'{level}%', None)
            item.set_action_and_target_value('win.zoom_percent', GLib.Variant.new_int32(level))
            levels.append_item(item)
        menu.append_section(None, levels)
        self.zoom_button = Gtk.MenuButton(menu_model=menu, tooltip_text=_('zoom_menu_tip'),
                                          direction=Gtk.ArrowType.UP, valign=Gtk.Align.CENTER)
        self.zoom_button.add_css_class('flat')
        self.zoom_button.add_css_class('status-menu-btn')

    def fit(self, mode):
        """Fit the page to the canvas and keep it fitted while the window is resized."""
        w = self.window
        if not w.doc:
            return
        session = w._active_session
        session.fit_mode = mode
        session.fit_to_view = True
        w._schedule_fit_document(session)

    # -- go to page ----------------------------------------------------------
    def _build_page_popover(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10, margin_bottom=10,
                      margin_start=10, margin_end=10)
        row = Gtk.Box(spacing=8)
        self.page_entry = Gtk.Entry(width_chars=6, max_width_chars=6, input_purpose=Gtk.InputPurpose.DIGITS,
                                    xalign=1)
        self.page_entry.update_property([Gtk.AccessibleProperty.LABEL], [_('go_to_page')])
        self.page_total = Gtk.Label()
        self.page_total.add_css_class('dim-label')
        go = Gtk.Button(label=_('go_to_page_action'))
        go.add_css_class('suggested-action')
        for widget in (self.page_entry, self.page_total, go):
            row.append(widget)
        self.page_error = Gtk.Label(xalign=0, visible=False)
        self.page_error.add_css_class('error')
        self.page_error.add_css_class('caption')
        box.append(row)
        box.append(self.page_error)
        self.page_popover = Gtk.Popover(child=box)
        self.page_button = Gtk.MenuButton(popover=self.page_popover, tooltip_text=_('go_to_page_tip'),
                                          direction=Gtk.ArrowType.UP, valign=Gtk.Align.CENTER)
        self.page_button.add_css_class('flat')
        self.page_button.add_css_class('status-menu-btn')
        self.page_popover.connect('show', self._page_popover_shown)
        self.page_entry.connect('changed', lambda _entry: self._requested_page())
        self.page_entry.connect('activate', self._go_to_entered_page)
        go.connect('clicked', self._go_to_entered_page)

    def ask_page(self):
        self.page_button.popup()

    def _page_popover_shown(self, _popover):
        w = self.window
        self.page_total.set_text(_('go_to_page_total', w.doc.page_count if w.doc else 0))
        self.page_entry.set_text(str(w.current_page_index + 1))
        self.page_entry.grab_focus()
        self.page_entry.select_region(0, -1)

    def _requested_page(self):
        """Page index typed into the entry, or None after showing why it is not valid."""
        count = self.window.doc.page_count if self.window.doc else 0
        text = self.page_entry.get_text().strip()
        number = int(text) if text.isdecimal() else 0
        valid = 1 <= number <= count
        self.page_error.set_text(_('go_to_page_invalid', count))
        self.page_error.set_visible(bool(text) and not valid)
        if text and not valid:
            self.page_entry.add_css_class('error')
        else:
            self.page_entry.remove_css_class('error')
        return number - 1 if valid else None

    def _go_to_entered_page(self, _widget):
        page = self._requested_page()
        if page is not None:
            self.page_popover.popdown()
            self.go_to(page)
            self.window.pdf_view.grab_focus()

    def go_to(self, page, end=False):
        """Show a page from its top, or from its bottom when reading backwards."""
        w = self.window
        if not w.doc or not 0 <= page < pdf_handler.get_page_count(w.doc):
            return False
        source = w.doc
        if w.inline_editor_widget is not None:
            w._apply_and_hide_editor(force_apply=True)
        w._load_page(page)
        if w.continuous_view.enabled:
            w.continuous_view.goto(page)
            return True

        def position():
            if w.doc is source and w.current_page_index == page:
                adjustment = w.pdf_scroll.get_vadjustment()
                adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size() if end
                                     else adjustment.get_lower())
            return GLib.SOURCE_REMOVE
        GLib.timeout_add(60, position)
        return True

    # -- keyboard --------------------------------------------------------------
    def _typing(self):
        """True while a text field or an open editor on the page owns the keyboard."""
        w = self.window
        focus = w.get_focus()
        return (w.inline_editor_widget is not None
                or getattr(getattr(w, 'form_tools', None), 'inline_editor', None) is not None
                or isinstance(focus, (Gtk.Editable, Gtk.TextView)))

    def handle_key(self, keyval, state, canvas=False):
        """Reading keys; ``canvas`` is True when the document itself has the focus."""
        w = self.window
        if not w.doc or self._typing() or state & Gdk.ModifierType.ALT_MASK:
            return False
        control = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if keyval in HOME_KEYS or keyval in END_KEYS:
            return self.go_to(0 if keyval in HOME_KEYS else w.doc.page_count - 1)
        if control:
            return False
        if keyval in PAGE_KEYS:
            return self.turn(PAGE_KEYS[keyval])
        if not (canvas and w.view_mode):
            return False
        if keyval in SPACE_KEYS:
            return self.turn(-1 if state & Gdk.ModifierType.SHIFT_MASK else 1)
        horizontal = w.pdf_scroll.get_hadjustment()
        if (keyval in (Gdk.KEY_Left, Gdk.KEY_Right) and not w.continuous_view.enabled
                and horizontal.get_upper() <= horizontal.get_page_size() + 1):
            self.go_to(w.current_page_index + (1 if keyval == Gdk.KEY_Right else -1))
            return True
        return False

    def turn(self, direction):
        """Scroll one screen, continuing on the neighbouring page at the end of this one."""
        w = self.window
        adjustment = w.pdf_scroll.get_vadjustment()
        last = max(adjustment.get_lower(), adjustment.get_upper() - adjustment.get_page_size())
        value = adjustment.get_value()
        at_edge = value >= last - 1 if direction > 0 else value <= adjustment.get_lower() + 1
        if at_edge and not w.continuous_view.enabled:
            self.go_to(w.current_page_index + direction, end=direction < 0)
        else:
            target = value + direction * adjustment.get_page_size() * 0.9
            adjustment.set_value(max(adjustment.get_lower(), min(last, target)))
        return True
