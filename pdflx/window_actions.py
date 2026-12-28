"""Window actions, input controllers, and which controls are available."""
from .i18n import _, get_setting, set_setting
from gi.repository import Gtk, Gio, GLib, Gdk
from . import constants, desktop, preferences
from . import pdf_handler
from .quick_guide_dialog import QuickGuideDialog
from .about_window import AboutWindow
import logging

logger = logging.getLogger(__name__)


class ActionsMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _setup_controllers(self):
        """Setup controllers."""
        drop_target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop_target.connect('drop', self.on_drop)
        self.add_controller(drop_target)

        scroll_controller = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll_controller.connect('scroll', self.on_scroll_zoom)
        self.pdf_scroll.add_controller(scroll_controller)
        self.page_scroll_controller = scroll_controller

        motion_controller = Gtk.EventControllerMotion.new()
        motion_controller.connect('motion', self._on_pointer_motion)
        self.pdf_view.add_controller(motion_controller)

        click_controller = Gtk.GestureClick.new()
        click_controller.set_button(1)
        click_controller.connect('pressed', self.on_pdf_view_pressed)
        self.pdf_view.add_controller(click_controller)

        right_click_controller = Gtk.GestureClick.new()
        right_click_controller.set_button(3)
        right_click_controller.connect('pressed', self._on_right_click)
        self.pdf_view.add_controller(right_click_controller)

        middle_click_controller = Gtk.GestureClick.new()
        middle_click_controller.set_button(2)
        middle_click_controller.connect('pressed', self._on_middle_click)
        self.pdf_view.add_controller(middle_click_controller)

        key_controller = Gtk.EventControllerKey.new()
        key_controller.connect('key-pressed', self.on_key_pressed)
        self.add_controller(key_controller)

        drag_controller = Gtk.GestureDrag.new()
        drag_controller.set_button(Gdk.BUTTON_PRIMARY)
        drag_controller.connect("drag-begin", self.on_drag_begin)
        drag_controller.connect("drag-update", self.on_drag_update)
        drag_controller.connect("drag-end", self.on_drag_end)
        drag_controller.connect("cancel", lambda gesture, sequence: self.stamp_interaction.cancel())
        self.pdf_view.add_controller(drag_controller)
        # Keep click selection and double-click text editing active when the
        # drag gesture claims the same primary-button sequence.
        drag_controller.group(click_controller)

        thumbnail_drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        thumbnail_drop.connect('drop', self.on_thumbnail_drop)
        self.thumbnails_list.add_controller(thumbnail_drop)

    def _connect_actions(self):
        """Connect actions."""
        action_save_as = Gio.SimpleAction.new('save_as', None)
        action_save_as.connect('activate', self.on_save_as)
        self.add_action(action_save_as)

        action_export_as = Gio.SimpleAction.new('export_as', None)
        action_export_as.connect('activate', self.on_export_as)
        self.add_action(action_export_as)

        for fmt in ("docx", "txt"):
            act = Gio.SimpleAction.new(f"export_{fmt}", None)
            act.connect("activate", getattr(self, f"on_export_{fmt}"))
            self.add_action(act)

        action_print = Gio.SimpleAction.new('print', None)
        action_print.connect('activate', self.on_print_activated)
        self.add_action(action_print)

        action_about = Gio.SimpleAction.new('about', None)
        action_about.connect('activate', self.on_about_activated)
        self.add_action(action_about)

        action_updates = Gio.SimpleAction.new('check_updates', None)
        action_updates.connect('activate', self.on_check_updates)
        self.add_action(action_updates)

        action_new = Gio.SimpleAction.new('new', None)
        action_new.connect('activate', lambda a, p: self.on_new_clicked(None))
        self.add_action(action_new)

        action_open = Gio.SimpleAction.new('open', None)
        action_open.connect('activate', lambda a, p: self.on_open_clicked(None))
        self.add_action(action_open)

        action_recent = Gio.SimpleAction.new('open_recent', GLib.VariantType.new('s'))
        action_recent.connect('activate', lambda a, path: self.open_path(path.get_string()))
        self.add_action(action_recent)

        action_folder = Gio.SimpleAction.new('show_in_folder', None)
        action_folder.connect('activate', lambda a, p: desktop.show_in_folder(self, self.current_file_path))
        self.add_action(action_folder)

        action_preferences = Gio.SimpleAction.new('preferences', None)
        action_preferences.connect('activate', lambda a, p: preferences.PreferencesDialog(self).present(self))
        self.add_action(action_preferences)

        action_quick_guide = Gio.SimpleAction.new('quick_guide', None)
        action_quick_guide.connect('activate', self._on_quick_guide_activated)
        self.add_action(action_quick_guide)

        action_save = Gio.SimpleAction.new('save', None)
        action_save.connect('activate', lambda a, p: self.on_save_clicked(None))
        self.add_action(action_save)

        action_search = Gio.SimpleAction.new('search', None)
        action_search.connect('activate', lambda a, p: self._toggle_search())
        self.add_action(action_search)

        action_save_page = Gio.SimpleAction.new('save_page_pdf', None)
        action_save_page.connect('activate', self.on_save_page_pdf)
        self.add_action(action_save_page)

        for action_name, handler in (
            ('document_properties', self.on_document_properties),
            ('bookmarks', self.on_bookmarks),
            ('form_fields', self.on_form_fields),
            ('find_replace', self.on_find_replace),
            ('organize_pages', lambda a,p:self.organize_pages.open()),
            ('redact', lambda a,p:self.document_tools.redaction()),
            ('review', lambda a,p:self.document_tools.review()),
            ('sticky_note', lambda a,p:self.document_tools.start_note()),
            ('stamp', lambda a,p:self.document_tools.stamp()),
            ('comments', lambda a,p:self.document_tools.show_comments()),
            ('decorate', lambda a,p:self.document_tools.decorations()),
            ('crop', lambda a,p:self.document_tools.crop()),
            ('create_field', lambda a,p:self.form_tools.create_field()),
            ('flatten_forms', lambda a,p:self.document_tools.flatten()),
            ('add_table', self.on_add_table),
            ('paste_table', self.on_paste_table),
            ('add_signature', self.on_add_signature),
            ('sign_certificate', self.on_sign_certificate),
            ('export_range', self.on_export_range),
            ('export_page_png', lambda action, param: self.on_export_page_visual('png')),
            ('export_page_svg', lambda action, param: self.on_export_page_visual('svg')),
            ('extract_images', self.on_extract_images),
            ('extract_tables', self.on_extract_tables),
        ):
            action = Gio.SimpleAction.new(action_name, None)
            action.connect('activate', handler)
            self.add_action(action)

        action_undo = Gio.SimpleAction.new("undo", None)
        action_undo.connect("activate", lambda a, p: self.undo_manager.undo())
        self.add_action(action_undo)

        action_redo = Gio.SimpleAction.new("redo", None)
        action_redo.connect("activate", lambda a, p: self.undo_manager.redo())
        self.add_action(action_redo)

        current_confirm = bool(get_setting("confirm_delete_objects", True))
        self.action_confirm_delete = Gio.SimpleAction.new_stateful(
            'confirm_delete', None, GLib.Variant.new_boolean(current_confirm)
        )
        def on_confirm_delete_change(action, value):
            new_val = value.get_boolean()
            action.set_state(value)
            set_setting("confirm_delete_objects", new_val)
        self.action_confirm_delete.connect('change-state', on_confirm_delete_change)
        self.add_action(self.action_confirm_delete)

        action_close_tab = Gio.SimpleAction.new('close_tab', None)
        action_close_tab.connect('activate', self.on_close_tab)
        self.add_action(action_close_tab)

        from .form_builder import style as form_style, save_style as save_form_style
        action_guides = Gio.SimpleAction.new_stateful('alignment_guides', None,
                                                     GLib.Variant.new_boolean(form_style()['snap']))
        def on_guides(action, value):
            action.set_state(value)
            save_form_style({'snap': value.get_boolean()})
            forms = getattr(self, 'form_tools', None)
            if forms and forms.builder.snap.get_active() != value.get_boolean():
                forms.builder.snap.set_active(value.get_boolean())
        action_guides.connect('change-state', on_guides)
        self.add_action(action_guides)

        action_ai_settings = Gio.SimpleAction.new('ai_settings', None)
        action_ai_settings.connect('activate', lambda *_: self.ai_bar.open_settings())
        self.add_action(action_ai_settings)

        action_ai = Gio.SimpleAction.new('ai_assistant', None)
        action_ai.connect('activate', lambda *_: self.ai_bar.toggle())
        self.add_action(action_ai)

        action_next_tab = Gio.SimpleAction.new('next_tab', None)
        action_next_tab.connect('activate', self.on_next_tab)
        self.add_action(action_next_tab)

        action_prev_tab = Gio.SimpleAction.new('prev_tab', None)
        action_prev_tab.connect('activate', self.on_prev_tab)
        self.add_action(action_prev_tab)

        app = self.get_application()
        if app:
            app.set_accels_for_action("win.new", ["<Control>n"])
            app.set_accels_for_action("win.open", ["<Control>o"])
            app.set_accels_for_action("win.close_tab", ["<Control>w"])
            app.set_accels_for_action("win.next_tab", ["<Control>Page_Down", "<Control>Tab"])
            app.set_accels_for_action("win.prev_tab", ["<Control>Page_Up", "<Control><Shift>Tab", "<Control><Shift>ISO_Left_Tab"])
            app.set_accels_for_action("win.save", ["<Control>s"])
            app.set_accels_for_action("win.ai_assistant", ["<Control>k"])
            app.set_accels_for_action("win.find_replace", ["<Control>h"])
            app.set_accels_for_action("win.search", ["<Control>f"])
            app.set_accels_for_action("win.save_as", ["<Control><Shift>s"])
            app.set_accels_for_action("win.undo", ["<Control>z"])
            app.set_accels_for_action("win.redo", ["<Control>y", "<Control><Shift>z"])
            app.set_accels_for_action("win.print", ["<Control>p"])
            app.set_accels_for_action("win.quick_guide", ["F1"])
            app.set_accels_for_action("win.preferences", ["<Control>comma"])
            app.set_accels_for_action("win.rotate_page_cw", ["<Control><Shift>r"])
            app.set_accels_for_action("win.rotate_page_ccw", ["<Control><Shift>l"])

        action_rotate_cw = Gio.SimpleAction.new('rotate_page_cw', None)
        action_rotate_cw.connect('activate', lambda a, p: self.rotate_current_page(90))
        self.add_action(action_rotate_cw)

        action_rotate_ccw = Gio.SimpleAction.new('rotate_page_ccw', None)
        action_rotate_ccw.connect('activate', lambda a, p: self.rotate_current_page(-90))
        self.add_action(action_rotate_ccw)

    def _update_ui_state(self):
        """Update UI state."""
        placement=getattr(self,'_certificate_placement',None)
        if placement and (placement.source is not self.doc or self.view_mode):placement.cancel(False)
        if hasattr(self,'image_tools'):self.image_tools.sync()
        has_doc = self.doc is not None
        if hasattr(self,'document_tools'):
            context=getattr(self.document_tools,'_bubble_context',None)
            if context and context!=(self.doc,self.current_page_index,self.document_tools.editable()):
                self.document_tools.close_note_bubble()
        page_count = pdf_handler.get_page_count(self.doc) if self.doc else 0
        has_pages = page_count > 0
        can_go_prev = has_pages and self.current_page_index > 0
        can_go_next = has_pages and self.current_page_index < page_count - 1

        self.save_button.set_sensitive(has_doc and self.document_modified and not self._active_session.saving)
        if self.lookup_action("save"):
            self.lookup_action("save").set_enabled(has_doc and self.document_modified)
        self.lookup_action("save_as").set_enabled(has_doc)
        self.lookup_action("show_in_folder").set_enabled(has_doc and bool(self.current_file_path))
        self.navigation.update_state()
        self.logout_guard.sync()
        can_copy = getattr(self._active_session, 'can_copy', True)
        can_print = getattr(self._active_session, 'can_print', True)
        self.lookup_action("search").set_enabled(has_doc and can_copy)
        self.lookup_action("save_page_pdf").set_enabled(has_pages and can_copy)
        can_edit = getattr(self._active_session, 'can_edit', True)
        in_edit = not self.view_mode and can_edit
        for action_name in ('document_properties',):
            self.lookup_action(action_name).set_enabled(has_pages and in_edit)
        self.lookup_action('bookmarks').set_enabled(has_pages)
        for action_name in ('export_range', 'export_page_png', 'export_page_svg',
                            'extract_images', 'extract_tables'):
            self.lookup_action(action_name).set_enabled(has_pages and can_copy)
        for action_name in ("add_signature", "add_table", "paste_table", "redact", "review", "sticky_note", "decorate", "crop", "create_field", "flatten_forms"):
            self.lookup_action(action_name).set_enabled(has_pages and in_edit)
        self.lookup_action("sign_certificate").set_enabled(has_pages and in_edit and can_copy)
        self.lookup_action("comments").set_enabled(has_pages)
        self.lookup_action("stamp").set_enabled(has_pages and in_edit)
        self.lookup_action('form_fields').set_enabled(has_pages and in_edit)
        self.lookup_action('find_replace').set_enabled(has_pages and in_edit)
        self.lookup_action('organize_pages').set_enabled(has_pages)
        self.forms_tool_button.set_sensitive(has_pages and in_edit)
        self.document_tools_button.set_sensitive(has_pages and in_edit)
        self.signature_tool_button.set_sensitive(has_pages and in_edit)
        self.table_tool_button.set_sensitive(has_pages and in_edit)
        self.search_button.set_sensitive(has_doc and can_copy)
        for control in (self.search_button, self.save_button, self.mode_toggle_button,
                        self.toggle_sidebar_button, self.header_history):
            control.set_visible(has_doc and not self._at_home)
        returning = has_doc and self._at_home
        self.home_button.set_icon_name("go-previous-symbolic" if returning else "go-home-symbolic")
        self.home_button.set_tooltip_text(_("home_return_tip") if returning else _("home_button_tip"))
        for act_name in ("export_as", "export_docx", "export_txt"):
            act = self.lookup_action(act_name)
            if act:
                act.set_enabled(has_doc and can_copy)
        self.lookup_action("print").set_enabled(has_doc and can_print)
        if hasattr(self, 'features'):
            self.features.update_state()
            for button in (self.pages_tool_button, self.protect_tool_button):
                button.set_sensitive(has_pages)
        self.prev_button.set_sensitive(can_go_prev)
        self.next_button.set_sensitive(can_go_next)

        self.sidebar_add_page_button.set_sensitive(in_edit and has_doc)
        self.sidebar_duplicate_page_button.set_sensitive(in_edit and has_pages)
        if hasattr(self, 'mode_toggle_button'):
            self.mode_toggle_button.set_sensitive(has_doc and can_edit)
            target_label = _("mode_edit") if self.view_mode else _("mode_view")
            if hasattr(self, 'mode_toggle_label') and self.mode_toggle_label:
                self.mode_toggle_label.set_text(target_label)
                if hasattr(self, 'mode_toggle_icon') and self.mode_toggle_icon:
                    if self.view_mode:
                        self.mode_toggle_icon.set_from_icon_name("editor-pen-symbolic")
                    else:
                        self.mode_toggle_icon.set_from_icon_name("view-reveal-symbolic")
                if self.view_mode:
                    self.mode_toggle_button.add_css_class("suggested-action")
                    self.mode_toggle_button.remove_css_class("flat")
                else:
                    self.mode_toggle_button.remove_css_class("suggested-action")
                    self.mode_toggle_button.add_css_class("flat")
            else:
                self.mode_toggle_button.set_label(target_label)

        sidebar_tools = [self.select_tool_button, self.add_text_tool_button,
                         self.add_image_tool_button, self.drag_tool_button,
                         self.add_ellipse_tool_button, self.add_rectangle_tool_button,
                         self.pen_tool_button,
                         getattr(self, 'checkmark_tool_button', None),
                         getattr(self, 'cross_tool_button', None)]
        sidebar_tools.append(getattr(self, 'shapes_tool_button', None))
        for btn in sidebar_tools:
            if btn:
                btn.set_sensitive(in_edit and has_doc)
        self.select_tool_button.set_sensitive(has_pages)
        self.drag_tool_button.set_sensitive(has_pages)

        self._sync_tool_buttons_active()
        if hasattr(self, 'shapes_tool_button'):
            shape_icons = {'add_rectangle': 'editor-rectangle-symbolic',
                           'add_ellipse': 'editor-ellipse-symbolic',
                           'add_checkmark': 'editor-check-symbolic', 'add_cross': 'editor-cross-symbolic'}
            if self.tool_mode in shape_icons or self.tool_mode in ('add_shape', 'add_line'):
                self.shapes_tool_button.add_css_class('active')
            else:
                self.shapes_tool_button.remove_css_class('active')
        self._update_window_title()
            
        if hasattr(self, 'add_page_button'):
            self.add_page_button.set_sensitive(in_edit and has_doc)
        if hasattr(self, 'duplicate_page_button'):
            self.duplicate_page_button.set_sensitive(in_edit and has_pages)

        if hasattr(self, 'rotate_page_cw_button'):
            self.rotate_page_cw_button.set_sensitive(in_edit and has_pages)
        if hasattr(self, 'rotate_page_ccw_button'):
            self.rotate_page_ccw_button.set_sensitive(in_edit and has_pages)
        if self.lookup_action("rotate_page_cw"):
            self.lookup_action("rotate_page_cw").set_enabled(in_edit and has_pages)
        if self.lookup_action("rotate_page_ccw"):
            self.lookup_action("rotate_page_ccw").set_enabled(in_edit and has_pages)

        if hasattr(self, 'delete_page_button'):
            self.delete_page_button.set_sensitive(in_edit and has_doc and page_count > 1)

        if hasattr(self, 'symbols_button'):
            self.symbols_button.set_sensitive(in_edit and has_doc)

        shape_selected = self.selected_shape is not None
        stroke_selected = getattr(self, 'selected_stroke', None) is not None
        text_selected = self.selected_text is not None
        shape_controls_active = in_edit and (shape_selected or self.tool_mode in ("add_ellipse", "add_rectangle", "add_checkmark", "add_cross", "add_shape"))
        stroke_controls_active = in_edit and (stroke_selected or self.tool_mode in ("pen", "highlighter", "add_line"))
        view_text_selected = self.view_mode and (getattr(self, 'view_sel_rect', None) is not None or getattr(self, 'selected_word', None) is not None)
        format_enabled_base = in_edit and ((text_selected or self.tool_mode == "add_text") and
                               self.selected_image is None and not shape_selected and not stroke_selected)

        if hasattr(self, 'toolbar_row2'):
            self.toolbar_row2.set_visible(in_edit and has_doc)

        if hasattr(self, 'text_format_box'):
            self.text_format_box.set_visible(in_edit and (self.tool_mode == "add_text" or text_selected) and
                                             not shape_controls_active and not stroke_controls_active and self.selected_image is None)
            self.text_format_sep.set_visible(False)

        self.font_combo.set_sensitive(format_enabled_base and not self.font_scan_in_progress)
        self.font_size_spin.set_sensitive(format_enabled_base)
        self.color_button.set_sensitive(format_enabled_base)
        if self.bold_button: self.bold_button.set_sensitive(format_enabled_base)
        if self.italic_button: self.italic_button.set_sensitive(format_enabled_base)
        if hasattr(self, 'underline_button') and self.underline_button:
            self.underline_button.set_sensitive(format_enabled_base)
        if hasattr(self, 'strikethrough_button') and self.strikethrough_button:
            self.strikethrough_button.set_sensitive(format_enabled_base)
        for btn in [getattr(self, 'align_left_button', None), getattr(self, 'align_center_button', None),
                    getattr(self, 'align_right_button', None), getattr(self, 'align_justify_button', None)]:
            if btn: btn.set_sensitive(format_enabled_base)

        if hasattr(self, 'shape_toolbar_box'):
            self.shape_toolbar_box.set_visible(shape_controls_active)
            self.shape_toolbar_sep.set_visible(False)

        self.shape_fill_button.set_sensitive(shape_controls_active)
        self.shape_stroke_button.set_sensitive(shape_controls_active)
        self.shape_stroke_width_spin.set_sensitive(shape_controls_active)
        self.shape_transparent_toggle.set_sensitive(shape_controls_active)

        if hasattr(self, 'stroke_toolbar_box'):
            self.stroke_toolbar_box.set_visible(stroke_controls_active)
            self.stroke_toolbar_sep.set_visible(False)

        if hasattr(self, 'stroke_color_button'):
            self.stroke_color_button.set_sensitive(stroke_controls_active)
        if hasattr(self, 'stroke_width_spin'):
            self.stroke_width_spin.set_sensitive(stroke_controls_active)

        selected_obj = self.selected_text or self.selected_image or self.selected_shape or getattr(self, 'selected_stroke', None)
        has_selected_obj = in_edit and (selected_obj is not None)

        if hasattr(self, 'rotation_toolbar_box'):
            self.rotation_toolbar_box.set_visible(has_selected_obj)
            self.rotation_toolbar_sep.set_visible(has_selected_obj)
            self.rotation_toolbar_box.set_sensitive(has_selected_obj)
            self._update_rotation_controls(selected_obj)

        if hasattr(self, 'tool_context_label'):
            tool_labels = {
                'select': 'tool_select', 'drag': 'tool_drag',
                'add_text': 'tool_add_text', 'add_image': 'tool_add_image',
                'pen': 'tool_pen', 'highlighter': 'tool_highlighter',
                'erase_highlight': 'tool_erase_highlight',
                'signature': 'signature_add',
                'form_create': 'tool_create_field', 'form_reposition': 'form_redraw_bounds',
                'add_rectangle': 'tool_rectangle', 'add_ellipse': 'tool_ellipse',
                'add_checkmark': 'tool_checkmark', 'add_cross': 'tool_cross',
                'add_shape': 'tool_shape', 'add_line': 'tool_line_label',
            }
            self.tool_context_label.set_text(_(tool_labels.get(self.tool_mode, 'tool_select')))
            active_controls = (self.text_format_box.get_visible() or
                               self.shape_toolbar_box.get_visible() or
                               self.stroke_toolbar_box.get_visible() or
                               self.rotation_toolbar_box.get_visible())
            self.toolbar_hint.set_text(_("toolbar_select_hint") if self.tool_mode == 'select' else
                                       _("toolbar_drag_hint") if self.tool_mode == 'drag' else
                                       _("toolbar_image_hint") if self.tool_mode == 'add_image' else
                               _("toolbar_erase_highlight_hint") if self.tool_mode == 'erase_highlight' else
                                       _("signature_click_hint") if self.tool_mode == "signature" else "")
            self.toolbar_hint.set_visible(not active_controls and bool(self.toolbar_hint.get_text()))

        if hasattr(self, 'highlight_button'):
            self.highlight_button.set_sensitive(can_edit and has_doc)
        if hasattr(self, 'remove_highlight_button'):
            self.remove_highlight_button.set_sensitive(can_edit and has_doc)
        if hasattr(self, 'highlight_color_button'):
            self.highlight_color_button.set_sensitive(can_edit and has_doc)

        if hasattr(self, 'zoom_slider'):
            self.zoom_slider.set_sensitive(has_pages)

        if hasattr(self, 'main_toolbar'):
            self.main_toolbar.set_visible(in_edit and has_doc)

        if shape_selected:
            self.shape_transparent_toggle.handler_block_by_func(self.on_shape_format_changed)
            self.shape_transparent_toggle.set_active(self.selected_shape.is_transparent)
            self.shape_transparent_toggle.handler_unblock_by_func(self.on_shape_format_changed)

        if text_selected:
            self._update_text_format_controls(self.selected_text)
        elif not self.inline_editor_widget:
            self._update_text_format_controls(None)

        if shape_selected:
            self._update_shape_format_controls(self.selected_shape)
        else:
            self._update_shape_format_controls(None)

        if stroke_selected:
            self._update_stroke_format_controls(self.selected_stroke)
        elif stroke_controls_active:
            self._update_stroke_format_controls(None)

        self.select_tool_button.get_style_context().remove_class('active')
        self.add_text_tool_button.get_style_context().remove_class('active')
        self.add_image_tool_button.get_style_context().remove_class('active')
        self.drag_tool_button.get_style_context().remove_class('active')
        self.add_ellipse_tool_button.get_style_context().remove_class('active')
        self.add_rectangle_tool_button.get_style_context().remove_class('active')
        if hasattr(self, 'pen_tool_button'):
            self.pen_tool_button.get_style_context().remove_class('active')
        if hasattr(self, 'highlight_button'):
            self.highlight_button.get_style_context().remove_class('active')
        if hasattr(self, 'checkmark_tool_button'):
            self.checkmark_tool_button.get_style_context().remove_class('active')
        if hasattr(self, 'cross_tool_button'):
            self.cross_tool_button.get_style_context().remove_class('active')

        if self.tool_mode == 'drag' and has_pages:
            self.drag_tool_button.add_css_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name('grab'))
        elif self.view_mode:
            if self.tool_mode == 'select':
                self.select_tool_button.add_css_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("text"))
        elif self.tool_mode == "select":
            self.select_tool_button.get_style_context().add_class('active')
            self.pdf_view.set_cursor(None)
        elif self.tool_mode == "add_text":
            self.add_text_tool_button.get_style_context().add_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
        elif self.tool_mode == "add_image":
            self.add_image_tool_button.get_style_context().add_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("cell"))
        elif self.tool_mode == "drag":
            self.drag_tool_button.get_style_context().add_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("move"))
        elif self.tool_mode == "add_ellipse":
            self.add_ellipse_tool_button.get_style_context().add_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
        elif self.tool_mode == "add_rectangle":
            self.add_rectangle_tool_button.get_style_context().add_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
        elif self.tool_mode == "add_checkmark":
            if hasattr(self, 'checkmark_tool_button'):
                self.checkmark_tool_button.get_style_context().add_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
        elif self.tool_mode == "add_cross":
            if hasattr(self, 'cross_tool_button'):
                self.cross_tool_button.get_style_context().add_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
        elif self.tool_mode == "pen":
            if hasattr(self, 'pen_tool_button'):
                self.pen_tool_button.get_style_context().add_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
        elif self.tool_mode == "highlighter":
            if hasattr(self, 'highlight_button'):
                self.highlight_button.get_style_context().add_class('active')
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
        elif self.tool_mode in ('form_create','form_reposition','stamp','sticky_note','certificate_signature'):
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name('crosshair'))

        loading = self._active_session is not None and self._active_session.loading
        if has_doc:
            if not self._at_home:
                self.stack.set_visible_child_name("editor")
        elif not loading:
            self.stack.set_visible_child_name("welcome")

        if has_doc:
            self.update_page_label()
        else:
            self.page_label.set_text(_("page_info_count").format(0, 0))
            self.zoom_label.set_text("100%")
            if not loading:
                self.status_label.set_text(_("status_open_or_drop"))
            self.set_title(constants.APP_NAME)
            self.document_modified = False

        self._update_undo_redo_buttons()
        if hasattr(self, "document_tools"):
            self.document_tools.refresh_comments()
        if hasattr(self,"form_tools"):
            self.form_tools.refresh()
        if hasattr(self,'scroll_mode_button'):
            self._sync_scroll_mode=True
            continuous=self._active_session.scroll_mode!='page'
            self.scroll_mode_button.set_active(continuous)
            self._update_scroll_mode_icon(continuous)
            self.scroll_mode_button.set_visible(has_doc)
            self._sync_scroll_mode=False
            self.continuous_view.sync()

    def on_check_updates(self, action=None, param=None):
        self.on_about_activated(None, None)
        self._about_window.check_updates()

    def on_about_activated(self, action, param):
        """Show pdfLX product information."""
        existing = getattr(self, '_about_window', None)
        if existing is None or existing._closed:
            self._about_window = AboutWindow(self)
        self._about_window.present()

    def _on_quick_guide_activated(self, action, param):
        """Display the interactive quick user guide dialog."""
        dialog = QuickGuideDialog(self)
        dialog.present()

    def _update_undo_redo_buttons(self, *args):
        """Sync undo/redo toolbar button sensitivity with UndoManager stacks."""
        if hasattr(self,'image_tools'):self.image_tools.sync()
        editable=bool(self.doc and getattr(self._active_session,'can_edit',True))
        can_fill=bool(self.doc and getattr(self.doc,'editor_can_fill_forms',getattr(self._active_session,'can_edit',True)))
        def allowed(stack):
            return bool(stack) and (editable or (can_fill and getattr(stack[-1],'form_fill_allowed',False))) and (not self.view_mode or getattr(stack[-1],'view_mode_allowed',False))
        undo_enabled=allowed(self.undo_manager.undo_stack)
        redo_enabled=allowed(self.undo_manager.redo_stack)
        self.undo_button.set_sensitive(undo_enabled)
        self.redo_button.set_sensitive(redo_enabled)
        if self.lookup_action('undo'):
            self.lookup_action('undo').set_enabled(undo_enabled)
        if self.lookup_action('redo'):
            self.lookup_action('redo').set_enabled(redo_enabled)

    def _toggle_view_edit_mode(self, button=None):
        """Toggle between read-only text-selection mode and interactive object edit mode."""
        self._cancel_table_drag()
        if hasattr(self,"stamp_interaction"):
            self.stamp_interaction.cancel()
        if hasattr(self,"form_tools"):
            self.form_tools.cancel_drag()
        self.view_mode = not self.view_mode
        if self.view_mode:
            self._apply_and_hide_editor()
            self.selected_text = None
            self.selected_image = None
            self.selected_shape = None
            self.selected_table = None
            self.selected_stroke = None
            self._pending_signature = None
            self.tool_mode = "select"
        else:
            self.view_sel_start = None
            self.view_sel_rect = None
            self.view_selected_text = ""
        self._update_ui_state()
        self.pdf_view.queue_draw()

    def _update_confirm_delete_menu_state(self, val: bool):
        """Update the confirm delete menu action state."""
        if hasattr(self, 'action_confirm_delete'):
            self.action_confirm_delete.set_state(GLib.Variant.new_boolean(val))
