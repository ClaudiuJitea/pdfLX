"""The tool column and the formatting toolbar."""
from .i18n import _
import os
from gi.repository import Gtk, Gdk
from .ui_components import (
    ColorSwatchButton, show_error_dialog, SymbolsPopover
)
from . import utils
import logging

logger = logging.getLogger(__name__)


class ToolbarsMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _on_font_scan_complete(self):
        """Callback when background system font scan finishes, populating font combo."""
        self.font_scan_in_progress = False
        utils.get_default_unicode_font_path()
        self._populate_font_combo()

        if not utils.UNICODE_FONT_PATH:
             show_error_dialog(self, _("font_warning_msg"), _("font_warning_title"))

        if not self.doc:
            self.status_label.set_text(_("fonts_loaded_open"))
        elif self.current_file_path:
            self.status_label.set_text(_("loaded").format(os.path.basename(self.current_file_path)))
        else:
            self.status_label.set_text(_("new_doc_loaded"))
        self._update_ui_state()

    def _populate_font_combo(self):
        """Populate font selector dropdown with discovered system fonts."""
        self.font_store.clear() 
        if utils.FONT_FAMILY_LIST_SORTED:
            for family_name in utils.FONT_FAMILY_LIST_SORTED:
                self.font_store.append([family_name, family_name])
            if len(self.font_store) > 0:
                self.font_combo.set_active(0)
            else:
                 self.font_store.append([_("font_none_error"), ""])
                 self.font_combo.set_active(0)
        else:
            self.font_store.append([_("font_none"), ""])
            self.font_combo.set_active(0)
            logger.warning("Utils.FONT_FAMILY_LIST_SORTED is empty.")
        
        self._update_ui_state()

    def _sync_tool_buttons_active(self):
        """Synchronize active state on sidebar tool buttons with current tool mode."""
        if hasattr(self, '_tool_buttons'):
            curr_mode = getattr(self, 'tool_mode', 'select')
            for t_id, btn in self._tool_buttons.items():
                if t_id == curr_mode:
                    btn.add_css_class("active")
                else:
                    btn.remove_css_class("active")

    def _create_tools_sidebar(self):
        """Create a sleek vertical toolbar on the side with icon-only tools and hover tooltips."""
        self.tools_sidebar = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            margin_start=2,
            margin_end=2,
            margin_top=4,
            margin_bottom=4
        )
        self.tools_sidebar.set_size_request(48, -1)
        self.tools_sidebar.add_css_class("tools-side-toolbar")

        self._tool_buttons = {}

        def _size_tool_btn(button):
            button.add_css_class("side-tool-btn")
            button.set_size_request(36, 36)
            button.set_halign(Gtk.Align.CENTER)
            icon = button.get_child()
            if isinstance(icon, Gtk.Image):
                icon.set_pixel_size(20)

        def _make_tool_btn(icon_name, tooltip_key, tool_id):
            btn = Gtk.Button.new_from_icon_name(icon_name)
            btn.set_tooltip_text(_(tooltip_key))
            btn.add_css_class("flat")
            _size_tool_btn(btn)
            btn.connect('clicked', self.on_tool_selected, tool_id)
            self._tool_buttons[tool_id] = btn
            return btn

        # 1. Navigation / Pointer Tools (Icon-only, hover tooltip)
        self.select_tool_button = _make_tool_btn("editor-pointer-symbolic", "tool_select_tip", "select")
        self.drag_tool_button = _make_tool_btn("editor-pan-symbolic", "tool_drag_tip", "drag")
        self.tools_sidebar.append(self.select_tool_button)
        self.tools_sidebar.append(self.drag_tool_button)

        self.tools_sidebar.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL, margin_top=2, margin_bottom=2))

        # 2. Content & Insert Tools (Icon-only, hover tooltip)
        self.add_text_tool_button = _make_tool_btn("editor-text-symbolic", "tool_add_text_tip", "add_text")
        self.add_image_tool_button = _make_tool_btn("editor-image-symbolic", "tool_add_image_tip", "add_image")

        self.symbols_button = Gtk.MenuButton()
        self.symbols_button.set_child(Gtk.Image(icon_name="editor-symbols-symbolic", pixel_size=20))
        self.symbols_button.set_tooltip_text(_("tooltip_symbols"))
        self.symbols_button.add_css_class("flat")
        _size_tool_btn(self.symbols_button)
        self.symbols_popover = SymbolsPopover(editor_window=self)
        self.symbols_button.set_popover(self.symbols_popover)

        self.tools_sidebar.append(self.add_text_tool_button)
        self.tools_sidebar.append(self.add_image_tool_button)
        self.table_tool_button = Gtk.Button.new_from_icon_name("editor-table-symbolic")
        self.table_tool_button.set_tooltip_text(_("table_add"))
        self.table_tool_button.add_css_class("flat")
        _size_tool_btn(self.table_tool_button)
        self.table_tool_button.connect("clicked", self.on_add_table)
        self.tools_sidebar.append(self.table_tool_button)
        self.tools_sidebar.append(self.symbols_button)
        self.signature_tool_button = Gtk.Button.new_from_icon_name("editor-signature-symbolic")
        self.signature_tool_button.set_tooltip_text(_("signature_add"))
        self.signature_tool_button.add_css_class("flat")
        _size_tool_btn(self.signature_tool_button)
        self.signature_tool_button.connect("clicked", self.on_add_signature)
        self._tool_buttons["signature"] = self.signature_tool_button
        self.tools_sidebar.append(self.signature_tool_button)

        self.forms_tool_button = Gtk.MenuButton(icon_name='editor-form-symbolic',
                                                tooltip_text=_("menu_form_fields"))
        self.forms_tool_button.add_css_class('flat')
        _size_tool_btn(self.forms_tool_button)
        forms_popover = Gtk.Popover(position=Gtk.PositionType.RIGHT)
        forms_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                            margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        # Single-field creation lives in the Build & Fill panel; flattening is
        # the one-way finishing step, so it sits apart below a separator.
        for entry in (
            ('form_fields', 'tool_fill_forms', 'editor-match-style-symbolic'),
            None,
            ('flatten_forms', 'tool_flatten', 'editor-flatten-symbolic'),
        ):
            if entry is None:
                forms_box.append(Gtk.Separator(margin_top=2, margin_bottom=2))
                continue
            action, key, icon = entry
            button = Gtk.Button(action_name=f'win.{action}', tooltip_text=_(key + '_tip'))
            button.add_css_class('flat')
            row = Gtk.Box(spacing=10)
            row.append(Gtk.Image(icon_name=icon, pixel_size=20))
            row.append(Gtk.Label(label=_(key), xalign=0, hexpand=True))
            button.set_child(row)
            button.connect('clicked', lambda button: forms_popover.popdown())
            forms_box.append(button)
        forms_popover.set_child(forms_box)
        self.forms_tool_button.set_popover(forms_popover)
        self.tools_sidebar.append(self.forms_tool_button)
        self.bookmarks_tool_button = Gtk.Button(icon_name='editor-bookmark-symbolic',
                                                action_name='win.bookmarks',tooltip_text=_("menu_bookmarks"))
        self.bookmarks_tool_button.add_css_class('flat')
        _size_tool_btn(self.bookmarks_tool_button)
        self.tools_sidebar.append(self.bookmarks_tool_button)

        self.document_tools_button = Gtk.MenuButton(icon_name='editor-document-tools-symbolic',
                                                    tooltip_text=_("menu_more_tools"))
        self.document_tools_button.add_css_class('flat')
        _size_tool_btn(self.document_tools_button)
        tools_popover = Gtk.Popover(position=Gtk.PositionType.RIGHT)
        tools_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                            margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        for entry in (
            'menu_section_review',
            ('review', 'tool_add_review', 'editor-review-symbolic'),
            ('comments', 'tool_comments', 'editor-comments-symbolic'),
            'menu_section_page_look',
            ('decorate', 'tool_decorate', 'editor-watermark-symbolic'),
            ('crop', 'tool_crop', 'editor-crop-symbolic'),
            'menu_section_protect',
            ('redact', 'tool_redact', 'editor-redact-symbolic'),
        ):
            if isinstance(entry, str):
                header = Gtk.Label(label=_(entry), xalign=0, margin_start=8, margin_top=6 if tools_box.get_first_child() else 0)
                header.add_css_class('pdflx-menu-section')
                tools_box.append(header)
                continue
            action, label, icon = entry
            button = Gtk.Button(action_name=f'win.{action}')
            button.add_css_class('flat')
            row = Gtk.Box(spacing=10)
            row.append(Gtk.Image(icon_name=icon, pixel_size=20))
            row.append(Gtk.Label(label=_(label), xalign=0, hexpand=True))
            button.set_child(row)
            button.connect('clicked', lambda button: tools_popover.popdown())
            tools_box.append(button)
        tools_popover.set_child(tools_box)
        self.document_tools_button.set_popover(tools_popover)
        self.tools_sidebar.append(self.document_tools_button)

        # Page and protection workflows share the header menu's models; the
        # models are attached once the feature controller exists.
        self.pages_tool_button = Gtk.MenuButton(icon_name='editor-pages-symbolic',
                                                tooltip_text=_("menu_group_pages"))
        self.protect_tool_button = Gtk.MenuButton(icon_name='channel-secure-symbolic',
                                                  tooltip_text=_("menu_group_protect"))
        for button in (self.pages_tool_button, self.protect_tool_button):
            button.add_css_class('flat')
            _size_tool_btn(button)
            self.tools_sidebar.append(button)

        self.tools_sidebar.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL, margin_top=2, margin_bottom=2))

        # 3. Drawing Tools (Icon-only, hover tooltip)
        self.pen_tool_button = _make_tool_btn("editor-pen-symbolic", "tool_pen_tip", "pen")
        self.tools_sidebar.append(self.pen_tool_button)

        self.tools_sidebar.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL, margin_top=2, margin_bottom=2))

        # 4. Shapes & Stamp Tools (Icon-only, hover tooltip)
        self.add_rectangle_tool_button = _make_tool_btn("editor-rectangle-symbolic", "tool_rectangle_tip", "add_rectangle")
        self.add_ellipse_tool_button = _make_tool_btn("editor-ellipse-symbolic", "tool_ellipse_tip", "add_ellipse")
        self.checkmark_tool_button = _make_tool_btn("editor-check-symbolic", "tool_checkmark_tip", "add_checkmark")
        self.cross_tool_button = _make_tool_btn("editor-cross-symbolic", "tool_cross_tip", "add_cross")

        self.shapes_tool_button = Gtk.MenuButton(icon_name='editor-shapes-symbolic',
                                                tooltip_text=_("tool_shapes_tip"))
        self.shapes_tool_button.add_css_class('flat')
        _size_tool_btn(self.shapes_tool_button)
        shapes_popover = Gtk.Popover(position=Gtk.PositionType.RIGHT)
        shapes_grid = Gtk.Grid(column_spacing=6, row_spacing=6,
                              margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        for index, button in enumerate((self.add_rectangle_tool_button, self.add_ellipse_tool_button,
                                        self.checkmark_tool_button, self.cross_tool_button)):
            shapes_grid.attach(button, index % 2, index // 2, 1, 1)
            button.connect('clicked', lambda _button: shapes_popover.popdown())
        shapes_popover.set_child(shapes_grid)
        self._shapes_grid, self._shapes_popover = shapes_grid, shapes_popover
        self.shapes_tool_button.set_popover(shapes_popover)
        self.tools_sidebar.append(self.shapes_tool_button)
        self.stamp_tool_button = Gtk.Button(icon_name='editor-stamp-symbolic',action_name='win.stamp',
                                           tooltip_text=_("tool_add_stamp"))
        self.stamp_tool_button.add_css_class('flat')
        _size_tool_btn(self.stamp_tool_button)
        self.tools_sidebar.append(self.stamp_tool_button)
        self._tool_buttons['stamp'] = self.stamp_tool_button

        self.tools_sidebar.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL, margin_top=2, margin_bottom=2))

        # 5. Highlight & Annotation Tools (Icon-only, hover tooltip)
        hl_icon = "editor-highlight-symbolic"
        self.highlight_button = Gtk.Button.new_from_icon_name(hl_icon)
        self.highlight_button.set_tooltip_text(_("highlight_tip"))
        self.highlight_button.add_css_class("flat")
        _size_tool_btn(self.highlight_button)
        self.highlight_button.connect("clicked", self.on_highlight_clicked)
        self._tool_buttons["highlighter"] = self.highlight_button
        self.tools_sidebar.append(self.highlight_button)

        rm_icon = "editor-erase-highlight-symbolic"
        self.remove_highlight_button = Gtk.Button.new_from_icon_name(rm_icon)
        self.remove_highlight_button.set_tooltip_text(_("erase_highlight_tip"))
        self.remove_highlight_button.add_css_class("flat")
        _size_tool_btn(self.remove_highlight_button)
        self.remove_highlight_button.connect("clicked", self.on_remove_highlight_clicked)
        self._tool_buttons["erase_highlight"] = self.remove_highlight_button
        self.tools_sidebar.append(self.remove_highlight_button)

        self.highlight_color_rgba = Gdk.RGBA()
        self.highlight_color_rgba.red, self.highlight_color_rgba.green, self.highlight_color_rgba.blue = self.highlighter_color
        self.highlight_color_rgba.alpha = 1.0
        self.highlight_color_button = ColorSwatchButton(compact=True)
        self.highlight_color_button.set_tooltip_text(_("highlight_color_tip"))
        _size_tool_btn(self.highlight_color_button)
        self.highlight_color_button.set_rgba(self.highlight_color_rgba)
        self.highlight_color_button.connect("color-set", self._on_highlight_color_changed)
        self.tools_sidebar.append(self.highlight_color_button)

        self.note_tool_button = Gtk.Button(icon_name='editor-sticky-note-symbolic', action_name='win.sticky_note',
                                           tooltip_text=_("tool_add_note"))
        self.note_tool_button.add_css_class('flat')
        _size_tool_btn(self.note_tool_button)

        # Final order: pointer, edit content, annotate, fill & sign, document.
        while child := self.tools_sidebar.get_first_child():
            self.tools_sidebar.remove(child)
        groups = (
            (self.select_tool_button, self.drag_tool_button),
            (self.add_text_tool_button, self.add_image_tool_button, self.shapes_tool_button,
             self.pen_tool_button, self.table_tool_button, self.symbols_button),
            (self.highlight_button, self.remove_highlight_button, self.highlight_color_button,
             self.note_tool_button, self.stamp_tool_button),
            (self.signature_tool_button, self.forms_tool_button),
            (self.pages_tool_button, self.bookmarks_tool_button, self.protect_tool_button,
             self.document_tools_button),
        )
        for index, group in enumerate(groups):
            if index:
                self.tools_sidebar.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL,
                                                        margin_top=3, margin_bottom=3))
            for button in group:
                self.tools_sidebar.append(button)

    def _create_main_toolbar(self):
        """Create main formatting toolbar for active tools."""
        self.main_toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.main_toolbar.add_css_class('toolbar')

        page_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        page_actions.add_css_class('linked')
        self.add_page_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self.add_page_button.set_tooltip_text(_("add_page_tip"))
        self.add_page_button.connect("clicked", self.on_add_page)
        page_actions.append(self.add_page_button)

        self.duplicate_page_button = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
        self.duplicate_page_button.set_tooltip_text(_("duplicate_page_tip"))
        self.duplicate_page_button.connect("clicked", self.on_duplicate_page)
        page_actions.append(self.duplicate_page_button)
        self.main_toolbar.append(page_actions)
        self.main_toolbar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        self.tool_context_label = Gtk.Label(xalign=0.0)
        self.tool_context_label.add_css_class('tool-context-label')
        self.main_toolbar.append(self.tool_context_label)

        # Formatting controls row (visible during text/shape/stroke editing)
        self.toolbar_row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, hexpand=True)
        self.main_toolbar.append(self.toolbar_row2)

        self.toolbar_hint = Gtk.Label(xalign=0.0, hexpand=True)
        self.toolbar_hint.add_css_class('toolbar-hint')
        self.toolbar_row2.append(self.toolbar_hint)

        self.text_format_sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_start=4, margin_end=4)
        self.toolbar_row2.append(self.text_format_sep)
        self.text_format_sep.set_visible(False)

        self.text_format_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.font_store = Gtk.ListStore(str, str)
        self.font_store.append([_("font_loading"), ""])
        self.font_combo = Gtk.ComboBox(model=self.font_store)
        cell = Gtk.CellRendererText()
        self.font_combo.pack_start(cell, True)
        self.font_combo.add_attribute(cell, "text", 0)
        self.font_combo.set_active(0)
        self.font_combo.set_tooltip_text(_("font_tip"))
        self.font_combo.connect("changed", self.on_text_format_changed)
        self.font_combo.set_sensitive(False)
        self.text_format_box.append(self.font_combo)

        self.font_size_spin = Gtk.SpinButton.new_with_range(6, 96, 1)
        self.font_size_spin.set_value(11)
        self.font_size_spin.set_tooltip_text(_("font_size_tip"))
        self.font_size_spin.connect("value-changed", self.on_text_format_changed)
        self.text_format_box.append(self.font_size_spin)

        self.bold_button = Gtk.ToggleButton(icon_name="format-text-bold-symbolic")
        self.bold_button.set_tooltip_text(_("bold_tip"))
        self.bold_button.connect("toggled", self.on_text_format_changed)
        self.text_format_box.append(self.bold_button)

        self.italic_button = Gtk.ToggleButton(icon_name="format-text-italic-symbolic")
        self.italic_button.set_tooltip_text(_("italic_tip"))
        self.italic_button.connect("toggled", self.on_text_format_changed)
        self.text_format_box.append(self.italic_button)

        self.underline_button = Gtk.ToggleButton(icon_name="format-text-underline-symbolic")
        self.underline_button.set_tooltip_text(_("underline_tip"))
        self.underline_button.connect("toggled", self.on_text_format_changed)
        self.text_format_box.append(self.underline_button)

        self.strikethrough_button = Gtk.ToggleButton(icon_name="format-text-strikethrough-symbolic")
        self.strikethrough_button.set_tooltip_text(_("strikethrough_tip"))
        self.strikethrough_button.connect("toggled", self.on_text_format_changed)
        self.text_format_box.append(self.strikethrough_button)

        align_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        align_box.add_css_class("linked")

        self.align_left_button = Gtk.ToggleButton(icon_name="format-justify-left-symbolic")
        self.align_left_button.set_tooltip_text(_("align_left_tip"))
        self.align_left_button.set_active(True)
        self.align_left_button.connect("toggled", self.on_text_format_changed)
        align_box.append(self.align_left_button)

        self.align_center_button = Gtk.ToggleButton(icon_name="format-justify-center-symbolic")
        self.align_center_button.set_tooltip_text(_("align_center_tip"))
        self.align_center_button.set_group(self.align_left_button)
        self.align_center_button.connect("toggled", self.on_text_format_changed)
        align_box.append(self.align_center_button)

        self.align_right_button = Gtk.ToggleButton(icon_name="format-justify-right-symbolic")
        self.align_right_button.set_tooltip_text(_("align_right_tip"))
        self.align_right_button.set_group(self.align_left_button)
        self.align_right_button.connect("toggled", self.on_text_format_changed)
        align_box.append(self.align_right_button)

        self.align_justify_button = Gtk.ToggleButton(icon_name="format-justify-fill-symbolic")
        self.align_justify_button.set_tooltip_text(_("align_justify_tip"))
        self.align_justify_button.set_group(self.align_left_button)
        self.align_justify_button.connect("toggled", self.on_text_format_changed)
        align_box.append(self.align_justify_button)

        self.text_format_box.append(align_box)

        self.color_button = ColorSwatchButton("editor-text-symbolic")
        default_rgba = Gdk.RGBA()
        default_rgba.parse("black")
        self.color_button.set_rgba(default_rgba)
        self.color_button.set_tooltip_text(_("color_tip"))
        self.color_button.connect("color-set", self.on_text_format_changed)
        self.text_format_box.append(self.color_button)
        self.toolbar_row2.append(self.text_format_box)

        self.shape_toolbar_sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_start=4, margin_end=4)
        self.toolbar_row2.append(self.shape_toolbar_sep)
        self.shape_toolbar_sep.set_visible(False)

        self.shape_toolbar_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.shape_fill_button = ColorSwatchButton("editor-fill-symbolic")
        self.shape_fill_button.set_title(_("shape_fill_dialog_title"))
        fill_rgba = Gdk.RGBA()
        fill_rgba.parse("white")
        self.shape_fill_button.set_rgba(fill_rgba)
        self.shape_fill_button.set_tooltip_text(_("shape_fill_tip"))
        self.shape_fill_button.connect("color-set", self.on_shape_format_changed)
        self.shape_toolbar_box.append(self.shape_fill_button)

        self.shape_transparent_toggle = Gtk.ToggleButton(label=_("transparent_label"))
        self.shape_transparent_toggle.set_active(True)
        self.shape_transparent_toggle.set_tooltip_text(_("shape_transparent_tip"))
        self.shape_transparent_toggle.connect("toggled", self.on_shape_format_changed)
        self.shape_toolbar_box.append(self.shape_transparent_toggle)

        self.shape_stroke_button = ColorSwatchButton("editor-outline-symbolic")
        self.shape_stroke_button.set_title(_("shape_stroke_dialog_title"))
        stroke_rgba = Gdk.RGBA()
        stroke_rgba.parse("black")
        self.shape_stroke_button.set_rgba(stroke_rgba)
        self.shape_stroke_button.set_tooltip_text(_("shape_stroke_tip"))
        self.shape_stroke_button.connect("color-set", self.on_shape_format_changed)
        self.shape_toolbar_box.append(self.shape_stroke_button)

        self.shape_stroke_width_spin = Gtk.SpinButton.new_with_range(0.5, 10, 0.5)
        self.shape_stroke_width_spin.set_value(2.0)
        self.shape_stroke_width_spin.set_tooltip_text(_("shape_width_tip"))
        self.shape_stroke_width_spin.connect("value-changed", self.on_shape_format_changed)
        self.shape_toolbar_box.append(self.shape_stroke_width_spin)
        self.toolbar_row2.append(self.shape_toolbar_box)
        self.shape_toolbar_box.set_visible(False)

        self.stroke_toolbar_sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_start=4, margin_end=4)
        self.toolbar_row2.append(self.stroke_toolbar_sep)
        self.stroke_toolbar_sep.set_visible(False)

        self.stroke_toolbar_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.stroke_color_button = ColorSwatchButton("editor-pen-symbolic")
        self.stroke_color_button.set_tooltip_text(_("stroke_color_tip"))
        stroke_color_rgba = Gdk.RGBA()
        stroke_color_rgba.parse("black")
        self.stroke_color_button.set_rgba(stroke_color_rgba)
        self.stroke_color_button.connect("color-set", self.on_stroke_format_changed)
        self.stroke_toolbar_box.append(self.stroke_color_button)

        self.stroke_width_spin = Gtk.SpinButton.new_with_range(0.5, 40, 0.5)
        self.stroke_width_spin.set_value(2.0)
        self.stroke_width_spin.set_tooltip_text(_("stroke_width_tip"))
        self.stroke_width_spin.connect("value-changed", self.on_stroke_format_changed)
        self.stroke_toolbar_box.append(self.stroke_width_spin)
        self.toolbar_row2.append(self.stroke_toolbar_box)
        self.stroke_toolbar_box.set_visible(False)

        self.rotation_toolbar_sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_start=4, margin_end=4)
        self.toolbar_row2.append(self.rotation_toolbar_sep)
        self.rotation_toolbar_sep.set_visible(False)

        self.rotation_toolbar_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)

        self.rotate_obj_ccw_button = Gtk.Button.new_from_icon_name("editor-rotate-left-symbolic")
        self.rotate_obj_ccw_button.set_tooltip_text(_("rotate_obj_ccw_tip"))
        self.rotate_obj_ccw_button.connect("clicked", self.on_rotate_object_ccw_clicked)
        self.rotation_toolbar_box.append(self.rotate_obj_ccw_button)

        self.rotate_obj_cw_button = Gtk.Button.new_from_icon_name("editor-rotate-right-symbolic")
        self.rotate_obj_cw_button.set_tooltip_text(_("rotate_obj_cw_tip"))
        self.rotate_obj_cw_button.connect("clicked", self.on_rotate_object_cw_clicked)
        self.rotation_toolbar_box.append(self.rotate_obj_cw_button)

        rot_adj = Gtk.Adjustment.new(0.0, 0.0, 360.0, 1.0, 15.0, 0.0)
        self.rotation_spin = Gtk.SpinButton(adjustment=rot_adj, climb_rate=1.0, digits=0)
        self.rotation_spin.set_wrap(True)
        self.rotation_spin.set_tooltip_text(_("rotation_angle_tip"))
        self.rotation_spin.connect("value-changed", self.on_object_rotation_spin_changed)
        self.rotation_toolbar_box.append(self.rotation_spin)

        rot_deg_lbl = Gtk.Label(label="°")
        rot_deg_lbl.add_css_class("dim-label")
        self.rotation_toolbar_box.append(rot_deg_lbl)

        self.rotate_obj_reset_button = Gtk.Button(label="0°")
        self.rotate_obj_reset_button.set_tooltip_text(_("rotation_reset_tip"))
        self.rotate_obj_reset_button.connect("clicked", self.on_rotate_object_reset_clicked)
        self.rotation_toolbar_box.append(self.rotate_obj_reset_button)

        self.toolbar_row2.append(self.rotation_toolbar_box)
        self.rotation_toolbar_box.set_visible(False)

    def on_tool_selected(self, button, tool_name):
        """Switch active editor tool mode (select, text, shapes, pen, highlighter)."""
        if hasattr(self,'form_tools') and not self.form_tools.finish_inline():return
        placement=getattr(self,'_certificate_placement',None)
        if placement and tool_name!='certificate_signature':placement.cancel(False)
        self._pan_start = None
        self._erase_drag = None
        self._cancel_table_drag()
        if hasattr(self,"stamp_interaction"):
            self.stamp_interaction.cancel()
        if hasattr(self,"form_tools"):
            self.form_tools.cancel_drag()
        if self.inline_editor_widget is not None:
             logger.debug(_("dbg_applying_changes_before_tool"))
             self._apply_and_hide_editor(force_apply=True)

        self.selected_table = None

        if self.selected_text:
            self.selected_text = None

        if self.selected_image:
            self.selected_image = None

        if self.selected_shape:
            self.selected_shape = None

        if hasattr(self, 'selected_stroke') and self.selected_stroke:
            self.selected_stroke = None

        self.pdf_view.queue_draw()

        if tool_name != "signature":
            self._pending_signature = None
        self.tool_mode = tool_name
        logger.debug(_("dbg_tool_changed", self.tool_mode))
        self._update_ui_state()
        if self.tool_mode in ("pen", "highlighter", "add_line"):
            self._update_stroke_format_controls(None)
        if self.tool_mode in ("add_shape", "add_rectangle") and hasattr(self, 'shape_tools'):
            self.shape_tools.sync_shape(None)
        if hasattr(self, 'form_tools'):
            self.form_tools.builder.sync_tool()
        self._update_cursor_for_tool()
