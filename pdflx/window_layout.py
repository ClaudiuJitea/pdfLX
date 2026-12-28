"""Window structure: header bar, sidebar, status bar, and title."""
from .i18n import _
import math
from gi.repository import Gtk, Gio, Adw, Gdk, Pango, GObject
from . import constants, navigation
from . import pdf_handler
from .welcome_view import WelcomeView 
from .ui_components import (
    PageThumbnailFactory
)
from .document_tool_ui import DocumentToolsController
from .form_ui import FormController
import logging

logger = logging.getLogger(__name__)


class LayoutMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _build_ui(self):
        """Build UI."""
        self.main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.document_view_stack=Gtk.Stack()
        self.document_view_stack.add_named(self.main_box,'normal')
        self.document_only_box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.document_view_stack.add_named(self.document_only_box,'document')
        self.toast_overlay = Adw.ToastOverlay(child=self.document_view_stack)
        self.set_content(self.toast_overlay)
        self.connect('notify::fullscreened',self._on_reader_fullscreen_changed)

        header = Adw.HeaderBar()
        header.add_css_class("top-headerbar")
        self.main_box.append(header)

        def icon_button(button):
            button.add_css_class("header-icon-btn")
            button.set_size_request(34, 34)
            button.set_valign(Gtk.Align.CENTER)
            child = button.get_child()
            if isinstance(child, Gtk.Image):
                child.set_pixel_size(16)
            return button

        left_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4,
                               valign=Gtk.Align.CENTER)
        left_actions.add_css_class("header-actions")
        header.pack_start(left_actions)

        # Navigation and file entry point.
        self.home_button = Gtk.Button.new_from_icon_name("go-home-symbolic")
        self.home_button.set_tooltip_text(_("home_button_tip"))
        self.home_button.connect("clicked", lambda w: self.go_to_welcome())
        self.home_button.add_css_class("flat")
        icon_button(self.home_button)
        left_actions.append(self.home_button)

        self.toggle_sidebar_button = Gtk.Button.new_from_icon_name("sidebar-show-symbolic")
        self.toggle_sidebar_button.set_tooltip_text(_("sidebar_toggle_tip"))
        self.toggle_sidebar_button.add_css_class("flat")
        self.toggle_sidebar_button.add_css_class("active")
        icon_button(self.toggle_sidebar_button)
        self.toggle_sidebar_button.connect("clicked", self._toggle_sidebar)
        left_actions.append(self.toggle_sidebar_button)

        self.recent_menu = Gio.Menu()
        self.open_button = Adw.SplitButton(valign=Gtk.Align.CENTER, menu_model=self.recent_menu,
                                           dropdown_tooltip=_("menu_open_recent"))
        open_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        open_icon = Gtk.Image.new_from_icon_name("document-open-symbolic")
        open_icon.set_pixel_size(16)
        open_box.append(open_icon)
        open_label = Gtk.Label(label=_("btn_open_doc"))
        open_box.append(open_label)
        self.open_button.set_child(open_box)
        self.open_button.set_tooltip_text(f"{_('btn_open_doc')} (Ctrl+O)")
        self.open_button.add_css_class("flat")
        self.open_button.add_css_class("header-text-btn")
        self.open_button.connect("clicked", self.on_open_clicked)
        left_actions.append(self.open_button)

        # Quiet history controls, separated from navigation.
        undo_redo_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        undo_redo_box.add_css_class("header-history")
        self.header_history = undo_redo_box

        self.undo_button = Gtk.Button.new_from_icon_name("editor-undo-symbolic")
        self.undo_button.set_tooltip_text(_("undo_tip"))
        self.undo_button.add_css_class("flat")
        icon_button(self.undo_button)
        self.undo_button.connect("clicked", lambda w: self.undo_manager.undo())
        undo_redo_box.append(self.undo_button)

        self.redo_button = Gtk.Button.new_from_icon_name("editor-redo-symbolic")
        self.redo_button.set_tooltip_text(_("redo_tip"))
        self.redo_button.add_css_class("flat")
        icon_button(self.redo_button)
        self.redo_button.connect("clicked", lambda w: self.undo_manager.redo())
        undo_redo_box.append(self.redo_button)

        left_actions.append(undo_redo_box)

        # Document identity stays centered.
        self.window_title = Adw.WindowTitle()
        self.window_title.add_css_class("header-document-title")
        self.window_title.set_title(constants.APP_NAME)
        self.window_title.set_subtitle(_("app_subtitle"))
        header.set_title_widget(self.window_title)

        # Document actions, ordered from search to editing.
        right_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6,
                                valign=Gtk.Align.CENTER)
        right_actions.add_css_class("header-actions")
        header.pack_end(right_actions)

        self.ai_button = Gtk.Button.new_from_icon_name("editor-ai-symbolic")
        self.ai_button.set_tooltip_text(f"{_('ai_title')} (Ctrl+K)")
        self.ai_button.add_css_class("flat")
        icon_button(self.ai_button)
        self.ai_button.connect("clicked", lambda *_: self.ai_bar.toggle())
        right_actions.append(self.ai_button)

        self.search_button = Gtk.Button.new_from_icon_name("edit-find-symbolic")
        self.search_button.set_tooltip_text(_("search_document_tip"))
        self.search_button.add_css_class("flat")
        icon_button(self.search_button)
        self.search_button.connect("clicked", self._toggle_search)
        right_actions.append(self.search_button)

        self.image_tools_button=Gtk.Button(icon_name='editor-image-tools-symbolic',visible=False)
        self.image_tools_button.set_tooltip_text(_("image_tools_tip"))
        self.image_tools_button.add_css_class('flat')
        icon_button(self.image_tools_button)
        self.image_tools_button.connect('clicked',lambda *_:self.image_tools.toggle())
        right_actions.append(self.image_tools_button)

        self.save_button = Gtk.Button(valign=Gtk.Align.CENTER)
        save_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        save_icon = Gtk.Image.new_from_icon_name("document-save-symbolic")
        save_icon.set_pixel_size(16)
        save_box.append(save_icon)
        save_label = Gtk.Label(label=_("btn_save"))
        save_box.append(save_label)
        self.save_button.set_child(save_box)
        self.save_button.set_tooltip_text(f"{_('btn_save')} (Ctrl+S)")
        self.save_button.add_css_class("header-save-btn")
        self.save_button.add_css_class("header-text-btn")
        self.save_button.connect("clicked", self.on_save_clicked)
        right_actions.append(self.save_button)

        self.mode_toggle_button = Gtk.Button(valign=Gtk.Align.CENTER)
        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.mode_toggle_icon = Gtk.Image.new_from_icon_name("editor-pen-symbolic")
        self.mode_toggle_icon.set_pixel_size(16)
        self.mode_toggle_label = Gtk.Label(label=_("mode_edit"))
        mode_box.append(self.mode_toggle_icon)
        mode_box.append(self.mode_toggle_label)
        self.mode_toggle_button.set_child(mode_box)
        self.mode_toggle_button.set_tooltip_text(_("mode_toggle_tip"))
        self.mode_toggle_button.add_css_class("suggested-action")
        self.mode_toggle_button.add_css_class("header-action-btn")
        self.mode_toggle_button.add_css_class("header-text-btn")
        self.mode_toggle_button.connect("clicked", self._toggle_view_edit_mode)
        right_actions.append(self.mode_toggle_button)

        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic")
        menu_button.add_css_class("flat")
        icon_button(menu_button)
        right_actions.append(menu_button)
        menu_button.set_tooltip_text(_("menu_main_tip"))
        # The grouped menu model is attached once the feature controller exists.
        self.main_menu_button = menu_button

        self.search_revealer = Gtk.Revealer()
        self.search_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        search_toolbar = Gtk.Box()
        search_toolbar.add_css_class("search-toolbar")
        search_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        search_clamp = Adw.Clamp(maximum_size=960, tightening_threshold=720, hexpand=True)
        search_clamp.set_child(search_box)
        search_toolbar.append(search_clamp)
        search_field = Gtk.Box(spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
        search_field.add_css_class("search-field")
        self.search_entry = Gtk.SearchEntry(hexpand=True)
        clear_icon = self.search_entry.get_last_child()
        if isinstance(clear_icon, Gtk.Image):
            clear_icon.set_from_icon_name('window-close-symbolic')
            clear_icon.set_pixel_size(14)
        self.search_entry.set_placeholder_text(_("search_placeholder"))
        self.search_entry.connect("search-changed", self._on_search_changed)
        self.search_entry.connect("activate", lambda entry: self._step_search(1))
        self.search_entry.connect("stop-search", lambda entry: self._hide_search())
        search_field.append(self.search_entry)
        self.search_count_label = Gtk.Label(label="", valign=Gtk.Align.CENTER,
                                          ellipsize=Pango.EllipsizeMode.END, max_width_chars=22,
                                          margin_start=8, margin_end=10)
        self.search_count_label.add_css_class("search-count")
        search_field.append(self.search_count_label)
        search_box.append(search_field)

        def search_control(button):
            button.add_css_class('flat')
            button.add_css_class('search-control')
            button.set_valign(Gtk.Align.CENTER)
            button.update_property([Gtk.AccessibleProperty.LABEL], [button.get_tooltip_text()])
            return button

        # Match options; any active option routes search through ops.text.
        options_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                              margin_top=12, margin_bottom=8, margin_start=12, margin_end=12)
        options_popover = Gtk.Popover(child=options_box)
        options_button = search_control(Gtk.MenuButton(icon_name='view-more-horizontal-symbolic',
                                                       tooltip_text=_("search_options"),
                                                       popover=options_popover))
        self.search_option_buttons = {}

        def search_options_changed(_button):
            active = any(button.get_active() for button in self.search_option_buttons.values())
            if active:
                options_button.add_css_class('search-options-active')
            else:
                options_button.remove_css_class('search-options-active')
            self._on_search_changed(self.search_entry)

        for key in ('case', 'word', 'regex'):
            toggle = Gtk.CheckButton(label=_(f"search_option_{key}"))
            toggle.connect('toggled', search_options_changed)
            self.search_option_buttons[key] = toggle
            options_box.append(toggle)
        options_box.append(Gtk.Separator(margin_top=4, margin_bottom=2))
        for title, action in ((_("replace_title"), 'win.find_replace'),
                              (_("menu_advanced_search"), 'win.advanced_search')):
            button = Gtk.Button(label=title, action_name=action)
            button.add_css_class('flat')
            button.connect('clicked', lambda _button: options_popover.popdown())
            options_box.append(button)
        search_field.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL,
                                          margin_top=10, margin_bottom=10, margin_end=4))
        navigation = Gtk.Box(spacing=2, valign=Gtk.Align.CENTER)
        self.search_prev_button = Gtk.Button.new_from_icon_name("go-up-symbolic")
        self.search_prev_button.set_tooltip_text(_("search_previous_tip"))
        search_control(self.search_prev_button)
        self.search_prev_button.set_sensitive(False)
        self.search_prev_button.connect("clicked", lambda button: self._step_search(-1))
        navigation.append(self.search_prev_button)
        self.search_next_button = Gtk.Button.new_from_icon_name("go-down-symbolic")
        self.search_next_button.set_tooltip_text(_("search_next_tip"))
        search_control(self.search_next_button)
        self.search_next_button.set_sensitive(False)
        self.search_next_button.connect("clicked", lambda button: self._step_search(1))
        navigation.append(self.search_next_button)
        search_field.append(navigation)
        search_field.append(options_button)
        close_search = Gtk.Button.new_from_icon_name("window-close-symbolic")
        close_search.set_tooltip_text(_("search_close_tip"))
        search_control(close_search)
        close_search.connect("clicked", lambda button: self._hide_search())
        search_field.append(close_search)
        self.search_revealer.set_child(search_toolbar)
        self.main_box.append(self.search_revealer)

        self.tab_view = Adw.TabView()
        self.tab_bar = Adw.TabBar()
        self.tab_bar.add_css_class('document-tabbar')
        self.tab_bar.set_view(self.tab_view)
        self.tab_bar.set_autohide(True)
        self.tab_bar.set_visible(False)

        new_tab_btn = Gtk.Button.new_from_icon_name("tab-new-symbolic")
        new_tab_btn.add_css_class("flat")
        new_tab_btn.set_tooltip_text(_("btn_new_doc"))
        new_tab_btn.connect("clicked", lambda b: self.on_new_clicked())
        self.tab_bar.set_end_action_widget(new_tab_btn)

        try:
            self.tab_bar.setup_extra_drop_target(Gdk.DragAction.COPY, [Gdk.FileList])
            self.tab_bar.connect("extra-drag-drop", self._on_tab_extra_drag_drop)
        except Exception:
            pass

        self.tab_view.connect("notify::selected-page", self._on_tab_selected_page_changed)
        self.tab_view.connect("close-page", self._on_tab_close_page)
        self.tab_view.connect("page-reordered", self._on_tab_page_reordered)

        self.main_box.append(self.tab_bar)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.main_box.append(self.stack)

        self.welcome_view = WelcomeView(parent_window=self)
        self.stack.add_named(self.welcome_view, "welcome")

        loading_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                              halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, vexpand=True)
        loading_box.append(Gtk.Spinner(spinning=True, width_request=32, height_request=32))
        self.loading_label = Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=60)
        self.loading_label.add_css_class("dim-label")
        loading_box.append(self.loading_label)
        self.stack.add_named(loading_box, "loading")

        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, wide_handle=False, vexpand=True, hexpand=True, shrink_start_child=False)
        
        self._create_sidebar()

        content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, vexpand=True)
        self._create_main_toolbar()
        # Scrolls in narrow windows; its full width would otherwise push the canvas off screen.
        toolbar_scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                              vscrollbar_policy=Gtk.PolicyType.NEVER)
        toolbar_scroller.set_child(self.main_toolbar)
        self.main_toolbar.bind_property('visible', toolbar_scroller, 'visible', GObject.BindingFlags.SYNC_CREATE)
        content_box.append(toolbar_scroller)
        
        self.pdf_scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True,
                                            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        self.pdf_view = Gtk.DrawingArea(content_width=1, content_height=1,
                                        hexpand=True, vexpand=True)
        self.pdf_view.set_focusable(True)
        self.pdf_view.set_draw_func(self.draw_pdf_page)
        self.pdf_view.connect("resize", self._on_fit_canvas_resize)
        self.pdf_view.add_css_class('pdf-view')

        self.pdf_overlay = Gtk.Overlay()
        self.pdf_overlay.set_child(self.pdf_view)

        self.pdf_viewport = Gtk.Viewport()
        self.pdf_viewport.set_child(self.pdf_overlay)
        self.pdf_scroll.set_child(self.pdf_viewport)
        from .continuous_view import ContinuousView
        self.continuous_view=ContinuousView(self)
        for adjustment in (self.pdf_scroll.get_hadjustment(), self.pdf_scroll.get_vadjustment()):
            adjustment.connect('value-changed', self._on_canvas_scrolled)
        
        self.document_surface=Gtk.Overlay(hexpand=True,vexpand=True)
        self.document_surface.set_child(self.pdf_scroll)
        content_box.append(self.document_surface)
        self._create_statusbar()
        content_box.append(self.status_bar_box)

        self.paned.set_end_child(content_box)
        self.paned.set_resize_start_child(False)
        self.paned.set_resize_end_child(True)
        self.paned.set_position(188)

        # Vertical toolbar on the side + dedicated Page Preview sidebar in paned
        self._create_tools_sidebar()
        self.editor_container = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0, vexpand=True, hexpand=True)
        # Scroll the tool column on short screens; without this its full height
        # becomes the window's minimum height and the window cannot be maximized.
        tools_scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                            propagate_natural_width=True, vexpand=True)
        tools_scroller.set_child(self.tools_sidebar)
        self.editor_container.append(tools_scroller)
        self.editor_container.append(self.paned)
        self.document_tools = DocumentToolsController(self)
        from .stamp_interaction import StampInteraction
        self.stamp_interaction = StampInteraction(self)
        self.editor_container.append(self.document_tools.sidebar)
        self.form_tools = FormController(self)
        self.editor_container.append(self.form_tools.sidebar)
        from .features import FeatureController
        self.features = FeatureController(self)
        self.main_menu_button.set_menu_model(self.features.build_main_menu())
        for button, model in ((self.pages_tool_button, self.features.pages_menu()),
                              (self.protect_tool_button, self.features.protect_menu())):
            popover = Gtk.PopoverMenu.new_from_model(model)
            button.set_popover(popover)
        # MenuButton positions its popover from its own direction (default DOWN), which
        # overrides the popover's position; in the vertical sidebar every menu opens to the
        # right so tall menus are not clipped below the window.
        child = self.tools_sidebar.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.MenuButton):
                child.set_direction(Gtk.ArrowType.RIGHT)
            child = child.get_next_sibling()
        from .image_editor_dialog import ImageToolsController
        self.image_tools=ImageToolsController(self,self.document_surface)
        from .organize_pages import OrganizePages
        self.organize_pages=OrganizePages(self,self.document_surface)
        from .shape_tools import ShapeTools
        self.shape_tools=ShapeTools(self)
        self.shape_tools.populate_menu(self._shapes_grid,self._shapes_popover)
        from .ai.panel import AiBar
        self.ai_bar=AiBar(self,self.document_surface)

        self.stack.add_named(self.tab_view, "editor")

        if self._active_session:
            self._create_tab_for_session(self._active_session)
            if getattr(self._active_session, 'bin_widget', None) is not None:
                if self.editor_container.get_parent() != self._active_session.bin_widget:
                    old_parent = self.editor_container.get_parent()
                    if old_parent:
                        old_parent.set_child(None)
                    self._active_session.bin_widget.set_child(self.editor_container)

        # Narrow windows keep every control but drop the text beside header icons.
        self.set_size_request(640, 480)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 980px"))
        for widget in (open_label, save_label, self.mode_toggle_label, self.zoom_slider):
            narrow.add_setter(widget, "visible", False)
        self.add_breakpoint(narrow)

    def _create_statusbar(self):
        """Keep status and page navigation aligned with the document canvas."""
        self.navigation = navigation.Navigation(self)
        self.status_bar_box = Gtk.CenterBox(orientation=Gtk.Orientation.HORIZONTAL)
        self.status_bar_box.add_css_class('statusbar')

        self.status_label = Gtk.Label(label=_('new_doc_loaded'), xalign=0.0)
        self.status_label.add_css_class('status-doc-label')
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.status_label.set_max_width_chars(48)
        self.status_label.set_valign(Gtk.Align.CENTER)
        self.status_label.set_tooltip_text(self.status_label.get_text())
        self.status_label.connect("notify::label", lambda label, pspec:
                                  label.set_tooltip_text(label.get_text()))
        status_info = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        status_icon = Gtk.Image(icon_name="text-x-generic-symbolic", pixel_size=14)
        status_icon.add_css_class("status-doc-icon")
        status_info.append(status_icon)
        status_info.append(self.status_label)
        self.status_bar_box.set_start_widget(status_info)

        center_nav_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        center_nav_box.add_css_class("status-control-group")
        
        self.prev_button = Gtk.Button.new_from_icon_name("go-previous-symbolic")
        self.prev_button.set_tooltip_text(_("prev_page_tip"))
        self.prev_button.connect("clicked", self.on_prev_page)
        self.prev_button.add_css_class("flat")
        self.prev_button.add_css_class("status-btn")

        self.page_label = Gtk.Label(label=_("page_info_count").format(0, 0))
        self.page_label.add_css_class("status-page-label")
        self.page_label.set_valign(Gtk.Align.CENTER)

        self.next_button = Gtk.Button.new_from_icon_name("go-next-symbolic")
        self.next_button.set_tooltip_text(_("next_page_tip"))
        self.next_button.connect("clicked", self.on_next_page)
        self.next_button.add_css_class("flat")
        self.next_button.add_css_class("status-btn")

        center_nav_box.append(self.prev_button)
        self.navigation.page_button.set_child(self.page_label)
        center_nav_box.append(self.navigation.page_button)
        center_nav_box.append(self.next_button)
        self.status_bar_box.set_center_widget(center_nav_box)

        zoom_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0, halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        zoom_box.add_css_class("status-control-group")

        zoom_out = Gtk.Button.new_from_icon_name("editor-zoom-out-symbolic")
        zoom_out.set_tooltip_text(_("zoom_out_tip"))
        zoom_out.connect("clicked", self.on_zoom_out)
        zoom_out.add_css_class("flat")
        zoom_out.add_css_class("status-btn")

        self.zoom_label = Gtk.Label(label="100%")
        self.zoom_label.add_css_class("status-zoom-label")
        self.zoom_label.set_width_chars(5)
        self.zoom_label.set_valign(Gtk.Align.CENTER)
        self.zoom_label.connect("notify::label", self._sync_zoom_slider)

        # Logarithmic scale: equal drag distance doubles or halves the zoom.
        self.zoom_slider = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, math.log2(0.1), math.log2(8.0), 0.01)
        self.zoom_slider.set_draw_value(False)
        self.zoom_slider.set_value(0.0)
        self.zoom_slider.set_size_request(120, -1)
        self.zoom_slider.set_valign(Gtk.Align.CENTER)
        self.zoom_slider.add_css_class("status-zoom-slider")
        self.zoom_slider.set_tooltip_text(_("zoom_slider_tip"))
        self.zoom_slider.update_property([Gtk.AccessibleProperty.LABEL], [_("zoom_slider_tip")])
        self.zoom_slider.connect("value-changed", self._on_zoom_slider_changed)

        zoom_in = Gtk.Button.new_from_icon_name("editor-zoom-in-symbolic")
        zoom_in.set_tooltip_text(_("zoom_in_tip"))
        zoom_in.connect("clicked", self.on_zoom_in)
        zoom_in.add_css_class("flat")
        zoom_in.add_css_class("status-btn")

        self.scroll_mode_button=Gtk.ToggleButton(icon_name='editor-page-scroll-symbolic')
        self.scroll_mode_button.add_css_class('flat')
        self.scroll_mode_button.add_css_class('status-btn')
        self.scroll_mode_button.set_valign(Gtk.Align.CENTER)
        self.scroll_mode_button.get_child().set_pixel_size(20)
        self.scroll_mode_button.connect('toggled',self._on_scroll_mode_changed)
        zoom_box.append(self.scroll_mode_button)
        zoom_box.append(zoom_out)
        zoom_box.append(self.zoom_slider)
        zoom_box.append(zoom_in)
        self.navigation.zoom_button.set_child(self.zoom_label)
        zoom_box.append(self.navigation.zoom_button)
        self.status_bar_box.set_end_widget(zoom_box)

        for button in (self.prev_button, self.next_button, zoom_out, zoom_in):
            button.set_valign(Gtk.Align.CENTER)
            image = button.get_child()
            if isinstance(image, Gtk.Image):
                image.set_pixel_size(16)

    def _toggle_sidebar(self, button=None):
        """Toggle sidebar visibility."""
        self.set_sidebar_visible(not self.sidebar_box.get_visible())

    def _update_window_title(self):
        """Update window title and Adw.WindowTitle widget."""
        if hasattr(self, 'window_title') and self.window_title:
            if self._active_session and self._active_session.doc and not self._at_home:
                title = self._active_session.display_title
                self.window_title.set_title(title)
                self.window_title.set_tooltip_text(title)
                page_count = pdf_handler.get_page_count(self._active_session.doc)
                self.window_title.set_subtitle(_("header_page_of", self.current_page_index + 1, page_count))
                if 0 <= self.current_page_index < page_count:
                    page = self.doc.load_page(self.current_page_index)
                    self.preview_page_name.set_text(_("page_info").format(self.current_page_index + 1))
                    details = f"{page.rect.width:.0f} × {page.rect.height:.0f} pt · {page.rotation}°"
                    self.preview_page_details.set_text(details)
                    self.preview_page_details.set_tooltip_text(details)
                self.set_title(f"{constants.APP_NAME} - {title}")
                if hasattr(self, 'page_count_badge') and self.page_count_badge:
                    self.page_count_badge.set_text(str(page_count))
            else:
                self.window_title.set_title(constants.APP_NAME)
                self.window_title.set_tooltip_text(None)
                self.preview_page_name.set_text(_("pages_label"))
                self.preview_page_details.set_text("—")
                self.preview_page_details.set_tooltip_text(None)
                self.window_title.set_subtitle(_("app_subtitle"))
                self.set_title(constants.APP_NAME)
                if hasattr(self, 'page_count_badge') and self.page_count_badge:
                    self.page_count_badge.set_text("0")

    def _create_sidebar(self):
        """Create a dedicated sidebar exclusively for document page previews and thumbnails."""
        self.sidebar_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=0,
            margin_start=0,
            margin_end=0,
            margin_top=0,
            margin_bottom=0
        )
        self.sidebar_box.set_size_request(172, -1)
        self.sidebar_box.add_css_class("editor-sidebar")
        self.sidebar_box.add_css_class("page-preview-sidebar")

        # 1. Pages / Document Preview Header
        pages_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        pages_header.add_css_class("sidebar-section-header")

        pages_icon = Gtk.Image.new_from_icon_name("editor-pages-symbolic")
        pages_icon.set_pixel_size(16)
        pages_icon.add_css_class("dim-label")
        pages_header.append(pages_icon)

        thumbnails_label = Gtk.Label(label=_("pages_label"), xalign=0.0, hexpand=True)
        thumbnails_label.add_css_class('sidebar-section-title')
        pages_header.append(thumbnails_label)

        self.page_count_badge = Gtk.Label(label="0")
        self.page_count_badge.add_css_class("sidebar-count-badge")
        pages_header.append(self.page_count_badge)

        self.hide_pages_button = Gtk.Button.new_from_icon_name("window-close-symbolic")
        self.hide_pages_button.set_tooltip_text(_("sidebar_hide_tip"))
        self.hide_pages_button.add_css_class("flat")
        self.hide_pages_button.add_css_class("pages-hide-button")
        self.hide_pages_button.connect("clicked", self._toggle_sidebar)
        pages_header.append(self.hide_pages_button)

        self.sidebar_box.append(pages_header)

        # Page action buttons row
        page_actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2, halign=Gtk.Align.FILL)
        page_actions_box.add_css_class("sidebar-actions-row")

        self.organize_pages_button = Gtk.Button(icon_name="editor-organize-symbolic", action_name="win.organize_pages",
                                                tooltip_text=_("organize_title"))
        page_actions_box.append(self.organize_pages_button)

        self.sidebar_add_page_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self.sidebar_add_page_button.set_tooltip_text(_("add_page_tip"))
        self.sidebar_add_page_button.connect("clicked", self.on_add_page)
        page_actions_box.append(self.sidebar_add_page_button)

        self.sidebar_duplicate_page_button = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
        self.sidebar_duplicate_page_button.set_tooltip_text(_("duplicate_page_tip"))
        self.sidebar_duplicate_page_button.connect("clicked", self.on_duplicate_page)
        page_actions_box.append(self.sidebar_duplicate_page_button)

        self.rotate_page_ccw_button = Gtk.Button.new_from_icon_name("editor-rotate-left-symbolic")
        self.rotate_page_ccw_button.set_tooltip_text(_("rotate_page_ccw_tip"))
        self.rotate_page_ccw_button.connect('clicked', lambda b: self.rotate_current_page(-90))
        self.rotate_page_ccw_button.add_css_class('flat')
        self.rotate_page_ccw_button.add_css_class('sidebar-action-btn')
        page_actions_box.append(self.rotate_page_ccw_button)

        self.rotate_page_cw_button = Gtk.Button.new_from_icon_name("editor-rotate-right-symbolic")
        self.rotate_page_cw_button.set_tooltip_text(_("rotate_page_cw_tip"))
        self.rotate_page_cw_button.connect('clicked', lambda b: self.rotate_current_page(90))
        self.rotate_page_cw_button.add_css_class('flat')
        self.rotate_page_cw_button.add_css_class('sidebar-action-btn')
        page_actions_box.append(self.rotate_page_cw_button)

        self.delete_page_button = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        self.delete_page_button.set_tooltip_text(_("delete_page_tip"))
        self.delete_page_button.connect('clicked', self.on_delete_page)
        self.delete_page_button.add_css_class('flat')
        self.delete_page_button.add_css_class('sidebar-action-btn')
        self.delete_page_button.add_css_class("page-delete-btn")
        page_actions_box.append(self.delete_page_button)

        for button in (self.sidebar_add_page_button, self.sidebar_duplicate_page_button,
                       self.rotate_page_ccw_button, self.rotate_page_cw_button,
                       self.delete_page_button):
            button.add_css_class("flat")
            button.add_css_class("sidebar-action-btn")
            button.set_hexpand(True)
            button.set_valign(Gtk.Align.CENTER)
            image = button.get_child()
            if isinstance(image, Gtk.Image):
                image.set_pixel_size(16)

        self.sidebar_box.append(page_actions_box)
        self.sidebar_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        # 2. Thumbnails GridView inside ScrolledWindow (occupies full height of the sidebar)
        factory = PageThumbnailFactory(editor_window=self)
        self.thumbnails_list = Gtk.GridView.new(None, factory)
        self.thumbnails_list.set_max_columns(1)
        self.thumbnails_list.set_min_columns(1)
        self.thumbnails_list.set_vexpand(True)
        self.thumbnails_list.add_css_class("thumbnail-gridview")

        self.thumbnail_selection_model = Gtk.SingleSelection(model=self.pages_model)
        self.thumbnails_list.set_model(self.thumbnail_selection_model)
        self.thumbnail_selection_model.connect("selection-changed", self.on_thumbnail_selected)

        thumbnails_scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        thumbnails_scroll.set_child(self.thumbnails_list)
        thumbnails_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.sidebar_box.append(thumbnails_scroll)

        page_details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        page_details.add_css_class("page-preview-footer")
        self.preview_page_name = Gtk.Label(xalign=0)
        self.preview_page_name.add_css_class("page-preview-name")
        self.preview_page_details = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.preview_page_details.add_css_class("page-preview-details")
        page_details.append(self.preview_page_name)
        page_details.append(self.preview_page_details)
        self.sidebar_box.append(page_details)
        self.paned.set_start_child(self.sidebar_box)

    def set_sidebar_visible(self, visible):
        self.sidebar_box.set_visible(visible)
        if visible:
            self.toggle_sidebar_button.add_css_class("active")
        else:
            self.toggle_sidebar_button.remove_css_class("active")
