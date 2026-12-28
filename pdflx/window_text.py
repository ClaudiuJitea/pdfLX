"""The on-page text editor and text formatting."""
import copy
from .undo_manager import EditObjectCommand, AddObjectCommand
from .i18n import _
import cairo
from gi.repository import Gtk, GLib, Gdk, Pango, PangoCairo
from . import pdf_handler
from . import utils
import logging
try:
    import pymupdf as fitz
except ImportError:
    import fitz

logger = logging.getLogger(__name__)


class TextMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _update_text_format_controls(self, text_obj):
        """Update text format controls."""
        if not text_obj or self.font_scan_in_progress:
            if self.tool_mode == "add_text":
                return
            if not self.font_scan_in_progress and self.font_combo.get_sensitive():
                self.font_combo.handler_block_by_func(self.on_text_format_changed)
                self.font_combo.set_active(0)
                self.font_combo.handler_unblock_by_func(self.on_text_format_changed)

            self.font_size_spin.handler_block_by_func(self.on_text_format_changed)
            self.font_size_spin.set_value(11)
            self.font_size_spin.handler_unblock_by_func(self.on_text_format_changed)

            default_rgba = Gdk.RGBA(); default_rgba.parse("black")
            self.color_button.handler_block_by_func(self.on_text_format_changed)
            self.color_button.set_rgba(default_rgba)
            self.color_button.handler_unblock_by_func(self.on_text_format_changed)

            if self.bold_button:
                self.bold_button.handler_block_by_func(self.on_text_format_changed)
                self.bold_button.set_active(False)
                self.bold_button.handler_unblock_by_func(self.on_text_format_changed)
            if self.italic_button:
                self.italic_button.handler_block_by_func(self.on_text_format_changed)
                self.italic_button.set_active(False)
                self.italic_button.handler_unblock_by_func(self.on_text_format_changed)
            if hasattr(self, 'underline_button') and self.underline_button:
                self.underline_button.handler_block_by_func(self.on_text_format_changed)
                self.underline_button.set_active(False)
                self.underline_button.handler_unblock_by_func(self.on_text_format_changed)
            if hasattr(self, 'strikethrough_button') and self.strikethrough_button:
                self.strikethrough_button.handler_block_by_func(self.on_text_format_changed)
                self.strikethrough_button.set_active(False)
                self.strikethrough_button.handler_unblock_by_func(self.on_text_format_changed)
            align_btns = [getattr(self, 'align_left_button', None), getattr(self, 'align_center_button', None),
                          getattr(self, 'align_right_button', None), getattr(self, 'align_justify_button', None)]
            for b in align_btns:
                if b:
                    b.handler_block_by_func(self.on_text_format_changed)
            cur_align = getattr(self, '_last_alignment', 'left')
            target_btn = getattr(self, 'align_left_button', None)
            if cur_align == 'center' and getattr(self, 'align_center_button', None):
                target_btn = self.align_center_button
            elif cur_align == 'right' and getattr(self, 'align_right_button', None):
                target_btn = self.align_right_button
            elif cur_align == 'justify' and getattr(self, 'align_justify_button', None):
                target_btn = self.align_justify_button

            for b in align_btns:
                if b and b != target_btn and b.get_active():
                    b.set_active(False)
            if target_btn and not target_btn.get_active():
                target_btn.set_active(True)

            for b in align_btns:
                if b:
                    b.handler_unblock_by_func(self.on_text_format_changed)
            return

        signals_blocked = False
        align_btns = [getattr(self, 'align_left_button', None), getattr(self, 'align_center_button', None),
                      getattr(self, 'align_right_button', None), getattr(self, 'align_justify_button', None)]
        try:
            widgets_to_block = [self.font_combo, self.font_size_spin, self.color_button, self.bold_button,
                                self.italic_button, getattr(self, 'underline_button', None),
                                getattr(self, 'strikethrough_button', None)] + [b for b in align_btns if b]
            for widget in widgets_to_block:
                if widget: widget.handler_block_by_func(self.on_text_format_changed)
            signals_blocked = True

            active_font_index = -1
            target_family_base = text_obj.font_family_base 
            normalized_target_family_base = target_family_base.replace(" ", "").lower() if target_family_base else ""

            if target_family_base and utils.FONT_FAMILY_LIST_SORTED:
                model = self.font_combo.get_model()
                if model:
                    for i, row in enumerate(model):
                        combo_family_key = row[1]
                        normalized_combo_key = combo_family_key.replace(" ", "").lower()
                        if normalized_combo_key == normalized_target_family_base:
                            active_font_index = i
                            break
                
                if active_font_index == -1:
                    logger.warning(f"Normalized font '{normalized_target_family_base}' from selected text not directly in combo. Trying partial on original names.")
                    for i, row in enumerate(model):
                        combo_family_key = row[1]
                        if target_family_base and combo_family_key and target_family_base.lower() in combo_family_key.lower():
                            active_font_index = i
                            break
                        elif target_family_base and combo_family_key and combo_family_key.lower() in target_family_base.lower():
                            active_font_index = i
                            break
                    if active_font_index == -1 and len(model) > 0:
                         active_font_index = 0 
                         logger.warning(f"No good match for '{target_family_base}' even with normalization/partial, defaulting combo to index 0.")


            if active_font_index != -1 and active_font_index < len(self.font_store):
                 self.font_combo.set_active(active_font_index)
            elif len(self.font_store) > 0:
                 self.font_combo.set_active(0)
            
            self.font_combo.set_tooltip_text(_("font_tip_original", text_obj.font_family_original))

            self.font_size_spin.set_value(text_obj.font_size)
            rgba = Gdk.RGBA(); rgba.red, rgba.green, rgba.blue = text_obj.color; rgba.alpha = 1.0
            self.color_button.set_rgba(rgba)
            if self.bold_button: self.bold_button.set_active(text_obj.is_bold)
            if self.italic_button: self.italic_button.set_active(text_obj.is_italic)
            if hasattr(self, 'underline_button') and self.underline_button:
                self.underline_button.set_active(getattr(text_obj, 'is_underline', False))
            if hasattr(self, 'strikethrough_button') and self.strikethrough_button:
                self.strikethrough_button.set_active(getattr(text_obj, 'is_strikethrough', False))

            cur_align = getattr(text_obj, 'alignment', 'left')
            target_btn = getattr(self, 'align_left_button', None)
            if cur_align == 'center' and getattr(self, 'align_center_button', None):
                target_btn = self.align_center_button
            elif cur_align == 'right' and getattr(self, 'align_right_button', None):
                target_btn = self.align_right_button
            elif cur_align == 'justify' and getattr(self, 'align_justify_button', None):
                target_btn = self.align_justify_button

            for b in align_btns:
                if b and b != target_btn and b.get_active():
                    b.set_active(False)
            if target_btn and not target_btn.get_active():
                target_btn.set_active(True)

            self._last_font_family = target_family_base
            self._last_font_size = text_obj.font_size
            self._last_color = text_obj.color
            self._last_is_bold = text_obj.is_bold
            self._last_is_italic = text_obj.is_italic
            self._last_is_strikethrough = getattr(text_obj, 'is_strikethrough', False)
            self._last_alignment = cur_align

        finally:
            if signals_blocked:
                widgets_to_unblock = [self.font_combo, self.font_size_spin, self.color_button, self.bold_button,
                                      self.italic_button, getattr(self, 'underline_button', None),
                                      getattr(self, 'strikethrough_button', None)] + [b for b in align_btns if b]
                for widget in widgets_to_unblock:
                    if widget: widget.handler_unblock_by_func(self.on_text_format_changed)

    def _get_current_alignment(self):
        """Get the current alignment string."""
        if hasattr(self, 'align_center_button') and self.align_center_button and self.align_center_button.get_active():
            return 'center'
        if hasattr(self, 'align_right_button') and self.align_right_button and self.align_right_button.get_active():
            return 'right'
        if hasattr(self, 'align_justify_button') and self.align_justify_button and self.align_justify_button.get_active():
            return 'justify'
        return 'left'

    def _get_current_format_settings(self):
        """Get the current format settings."""
        font_family_display = "Sans"
        font_pdf_name = "helv"
        iter = self.font_combo.get_active_iter()
        if iter:
            font_family_display = self.font_store[iter][0]
            font_pdf_name = self.font_store[iter][1]

        font_size = self.font_size_spin.get_value()

        rgba = self.color_button.get_rgba()
        color = (rgba.red, rgba.green, rgba.blue)

        is_bold = self.bold_button.get_active() if self.bold_button else False
        is_italic = self.italic_button.get_active() if self.italic_button else False
        is_underline = self.underline_button.get_active() if hasattr(self, 'underline_button') and self.underline_button else False
        is_strikethrough = self.strikethrough_button.get_active() if hasattr(self, 'strikethrough_button') and self.strikethrough_button else False
        alignment = self._get_current_alignment()

        return font_family_display, font_pdf_name, font_size, color, is_bold, is_italic, is_underline, is_strikethrough, alignment

    def _show_inline_editor(self, text_obj, click_x=None, click_y=None):
        """Edit directly over the selected PDF text."""
        self._hide_inline_editor()
        if not text_obj:
            return

        self.inline_editor_text_obj = text_obj
        self._inline_editor_preview_doc = None
        if text_obj.bbox and (not text_obj.is_new or getattr(text_obj,'is_baked',False)):
            try:
                preview = fitz.open()
                preview.insert_pdf(self.doc, from_page=self.current_page_index,
                                   to_page=self.current_page_index)
                preview_page = preview[0]
                if text_obj.is_new or getattr(text_obj,'_ghost_redacted',False):
                    key=(id(self.doc),self.current_page_index)
                    pdf_handler._page_snapshots[id(preview),0]=pdf_handler._page_snapshots[key]
                    pdf_handler._page_original_links[id(preview),0]=copy.deepcopy(pdf_handler._page_original_links.get(key,[]))
                    groups=[]
                    for group in (self.editable_texts,self.editable_shapes,self.editable_images,self.editable_strokes):
                        clones=[copy.deepcopy(obj) for obj in group if obj is not text_obj and obj.page_number==self.current_page_index]
                        for obj in clones:
                            obj.page_number=0
                        groups.append(clones)
                    success,error=pdf_handler.rebuild_page(preview,0,*groups[:3],all_strokes=groups[3])
                    if not success:
                        raise ValueError(error)
                else:
                    rect=fitz.Rect(text_obj.bbox)
                    rotation=getattr(text_obj,'rotation',0)
                    if rotation:
                        rect=(rect.quad*pdf_handler.get_rotation_matrix((rect.x0+rect.x1)/2,(rect.y0+rect.y1)/2,rotation)).rect
                    preview_page.add_redact_annot(rect,fill=False,cross_out=False)
                    preview_page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE,
                                                  graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                                  text=fitz.PDF_REDACT_TEXT_REMOVE)
                self._inline_editor_preview_doc = preview
            except Exception as error:
                if 'preview' in locals():
                    pdf_handler.release_page_snapshots(preview)
                    preview.close()
                logger.warning(f"Inline edit preview unavailable: {error}")

        frame = Gtk.Frame()
        frame.add_css_class("inline-editor-frame")
        frame.set_halign(Gtk.Align.START)
        frame.set_valign(Gtk.Align.START)

        tv = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        tv.set_left_margin(0)
        tv.set_right_margin(0)
        tv.set_top_margin(0)
        tv.set_bottom_margin(0)
        tv.set_accepts_tab(False)
        align_val = getattr(text_obj, 'alignment', 'left')
        if align_val == 'center':
            tv.set_justification(Gtk.Justification.CENTER)
        elif align_val == 'right':
            tv.set_justification(Gtk.Justification.RIGHT)
        elif align_val == 'justify':
            tv.set_justification(Gtk.Justification.FILL)
        else:
            tv.set_justification(Gtk.Justification.LEFT)
        tv.get_buffer().set_text(text_obj.text)
        if text_obj.is_new:
            buffer = tv.get_buffer()
            buffer.select_range(buffer.get_start_iter(), buffer.get_end_iter())
        tv.add_css_class("inline-editor-tv")
        tv.get_buffer().connect("changed", self._on_inline_editor_text_changed)
        frame.set_child(tv)

        focus_ctrl = Gtk.EventControllerFocus()
        focus_ctrl.connect("leave", self._on_inline_editor_focus_leave)
        tv.add_controller(focus_ctrl)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_inline_editor_key)
        tv.add_controller(key_ctrl)

        self.pdf_overlay.add_overlay(frame)
        self.inline_editor_widget = frame
        self.inline_editor_tv = tv
        self._inline_editor_font_provider = Gtk.CssProvider()
        self._inline_editor_font_zoom = None
        tv.get_style_context().add_provider(
            self._inline_editor_font_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._update_inline_editor_position()
        self.pdf_view.queue_draw()
        def focus_editor():
            self._inline_editor_focus_source = None
            if self.inline_editor_tv is tv and tv.get_root() is self:
                tv.grab_focus()
            # grab_focus() returns True on success. Returning that from an idle
            # callback would keep focusing this widget after it is detached.
            return GLib.SOURCE_REMOVE
        self._inline_editor_focus_source = GLib.idle_add(focus_editor)

    def _on_inline_editor_text_changed(self, buffer):
        if self.inline_editor_widget:
            self._update_inline_editor_position()
            self.pdf_view.queue_draw()

    def _hide_inline_editor(self):
        """Hide inline editor."""
        source=getattr(self,'_inline_editor_focus_source',None)
        if source:
            GLib.source_remove(source)
            self._inline_editor_focus_source=None
        widget=self.inline_editor_widget
        # Clear references before unparenting, which can emit focus-leave.
        self.inline_editor_widget = None
        self.inline_editor_tv = None
        self.inline_editor_text_obj = None
        self._inline_editor_bounds = None
        self._inline_editor_wrapped_text = None
        self._inline_editor_font_provider = None
        if widget:
            focus=self.get_focus()
            if focus and (focus is widget or focus.is_ancestor(widget)):
                self.set_focus(None)
            if widget.get_parent() is self.pdf_overlay:
                self.pdf_overlay.remove_overlay(widget)
        preview = getattr(self, '_inline_editor_preview_doc', None)
        if preview:
            pdf_handler.release_page_snapshots(preview)
            pdf_handler.invalidate_page_cache(preview)
            preview.close()
            self._inline_editor_preview_doc = None
            self.pdf_view.queue_draw()

    def _commit_inline_edit(self):
        """Commit inline edit."""
        if not hasattr(self, 'inline_editor_tv') or not self.inline_editor_tv or not self.inline_editor_text_obj:
            self._hide_inline_editor()
            return

        text_obj_to_apply = self.inline_editor_text_obj
        old_properties = copy.deepcopy(text_obj_to_apply.__dict__)

        buf = self.inline_editor_tv.get_buffer()
        new_text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        if getattr(self,'_inline_editor_wrapped_text',None) is not None:
            new_text=self._inline_editor_wrapped_text

        self._hide_inline_editor()

        def _calc_bbox(obj, text):
            """Calc bbox."""
            x1, y1 = obj.x, obj.y
            _surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
            _cr = cairo.Context(_surf)
            layout = PangoCairo.create_layout(_cr)
            desc = Pango.FontDescription.from_string(obj.font_family_base)
            if obj.is_bold: desc.set_weight(Pango.Weight.BOLD)
            if obj.is_italic: desc.set_style(Pango.Style.ITALIC)
            desc.set_absolute_size(int(obj.font_size * Pango.SCALE))
            layout.set_font_description(desc)
            layout.set_text(text or "A", -1)
            pw, ph = layout.get_size()
            calc_w = pw / Pango.SCALE
            if getattr(obj, 'bbox', None):
                old_w = obj.bbox[2] - obj.bbox[0]
                final_w = max(calc_w, old_w) if getattr(obj, 'alignment', 'left') != 'left' else calc_w
            else:
                final_w = calc_w
            return (x1, y1, x1 + final_w, y1 + ph / Pango.SCALE)

        if text_obj_to_apply.is_new and text_obj_to_apply not in self.editable_texts:
            text_obj_to_apply.text = new_text
            text_obj_to_apply.is_baked = True
            text_obj_to_apply.bbox = _calc_bbox(text_obj_to_apply, new_text)
            command = AddObjectCommand(self, text_obj_to_apply)
            command.execute()
            self.undo_manager.add_command(command)
            self._refresh_thumbnail(self.current_page_index)
        else:
            new_properties = copy.deepcopy(text_obj_to_apply.__dict__)
            new_properties['text'] = new_text
            if old_properties['text'] != new_text:
                x1, y1 = new_properties['bbox'][0], new_properties['bbox'][1]
                _surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
                _cr = cairo.Context(_surf)
                layout = PangoCairo.create_layout(_cr)
                desc = Pango.FontDescription.from_string(new_properties['font_family_base'])
                if new_properties.get('is_bold'): desc.set_weight(Pango.Weight.BOLD)
                if new_properties.get('is_italic'): desc.set_style(Pango.Style.ITALIC)
                desc.set_absolute_size(int(new_properties['font_size'] * Pango.SCALE))
                layout.set_font_description(desc)
                layout.set_text(new_text or "A", -1)
                pw, ph = layout.get_size()
                calc_w = pw / Pango.SCALE
                if old_properties.get('bbox'):
                    old_w = old_properties['bbox'][2] - old_properties['bbox'][0]
                    final_w = max(calc_w, old_w) if new_properties.get('alignment', 'left') != 'left' else calc_w
                else:
                    final_w = calc_w
                new_properties['bbox'] = (x1, y1, x1 + final_w, y1 + ph / Pango.SCALE)
                command = EditObjectCommand(self, text_obj_to_apply, old_properties, new_properties)
                command.execute()
                self.undo_manager.add_command(command)
                self._refresh_thumbnail(self.current_page_index)

        if text_obj_to_apply:
            self.selected_text = text_obj_to_apply
            self.pending_format_change_obj = text_obj_to_apply
            self.before_format_change_state = copy.deepcopy(text_obj_to_apply.__dict__)
            self._update_text_format_controls(text_obj_to_apply)

        self._update_ui_state()
        self.pdf_view.queue_draw()

    def _on_inline_editor_focus_leave(self, controller):
        """Commit active inline text edit when editor widget loses focus."""
        editor=controller.get_widget()
        if editor is not self.inline_editor_tv:
            return
        focus_widget = self.get_focus()
        if focus_widget:
            curr = focus_widget
            while curr:
                if curr == getattr(self, 'main_toolbar', None):
                    return
                curr = curr.get_parent()
                
        def commit_if_current():
            if self.inline_editor_tv is editor:
                self._commit_inline_edit()
            return GLib.SOURCE_REMOVE
        GLib.idle_add(commit_if_current)

    def _on_inline_editor_key(self, controller, keyval, keycode, state):
        """Use Escape to cancel and Ctrl+Enter to apply the edit."""
        if keyval == Gdk.KEY_Escape:
            self._hide_inline_editor()
            self._update_ui_state()
            self.pdf_view.queue_draw()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK:
            self._commit_inline_edit()
            return True
        return False

    def hide_text_editor(self):
        """Dismiss the inline text editing widget."""
        self._hide_inline_editor()

    def _apply_and_hide_editor(self, force_apply=False):
        """Commit pending changes and dismiss inline text editor."""
        self._commit_inline_edit()

    def _update_inline_editor_position(self):
        """Align the editable text with its original PDF bounding box."""
        if not getattr(self, 'inline_editor_widget', None) or not getattr(self, 'inline_editor_text_obj', None):
            return
        text_obj = self.inline_editor_text_obj
        font_px = max(1, text_obj.font_size * self.zoom_level)
        font = Pango.FontDescription.from_string(text_obj.font_family_base or "Sans")
        font.set_absolute_size(int(font_px * Pango.SCALE))
        if text_obj.is_bold:
            font.set_weight(Pango.Weight.BOLD)
        if text_obj.is_italic:
            font.set_style(Pango.Style.ITALIC)
        if self._inline_editor_font_zoom != self.zoom_level:
            # Use the family Pango parsed (e.g. "Times Roman" -> "Times") so the
            # TextView renders with the same font the layout below measures.
            family = (font.get_family() or "Sans").replace("\\", "\\\\").replace('"', '\\"')
            red, green, blue = (round(max(0, min(1, part)) * 255) for part in text_obj.color)
            self._inline_editor_font_provider.load_from_data(
                f'textview.inline-editor-tv {{ font-family: "{family}"; '
                f'font-size: {font_px:.1f}px; '
                f'font-weight: {"bold" if text_obj.is_bold else "normal"}; '
                f'font-style: {"italic" if text_obj.is_italic else "normal"}; '
                f'color: rgb({red}, {green}, {blue}); }} '
                f'textview.inline-editor-tv text {{ color: rgb({red}, {green}, {blue}); }}'.encode()
            )
            self._inline_editor_font_zoom = self.zoom_level
        da_w = max(self.pdf_view.get_allocated_width(), self.current_pdf_page_width)
        da_h = max(self.pdf_view.get_allocated_height(), self.current_pdf_page_height)
        h_adj = self.pdf_scroll.get_hadjustment()
        visible_left = h_adj.get_value() if h_adj else 0
        visible_right = visible_left + (h_adj.get_page_size() if h_adj and h_adj.get_page_size() > 0 else da_w)
        page_offset_x = max(0, (da_w - self.current_pdf_page_width) / 2)
        page_offset_y = max(0, (da_h - self.current_pdf_page_height) / 2)
        if text_obj.bbox:
            page = self.doc[self.current_page_index]
            vis_rect = (fitz.Rect(text_obj.bbox) * page.rotation_matrix).normalize()
            anchor_x = page_offset_x + vis_rect.x0 * self.zoom_level
            anchor_top = page_offset_y + vis_rect.y0 * self.zoom_level
            anchor_bottom = page_offset_y + vis_rect.y1 * self.zoom_level
            source_width = vis_rect.width * self.zoom_level
        else:
            anchor_x = page_offset_x + text_obj.x * self.zoom_level
            anchor_top = page_offset_y + text_obj.y * self.zoom_level
            anchor_bottom = anchor_top + text_obj.font_size * self.zoom_level
            source_width = 0

        buffer = self.inline_editor_tv.get_buffer()
        content = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
        ed_x = int(anchor_x)
        ed_y = int(anchor_top)
        max_width = max(40, min(visible_right - ed_x - 4,
                                page_offset_x + self.current_pdf_page_width - ed_x - 4))
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
        layout = PangoCairo.create_layout(cairo.Context(surface))
        layout.set_font_description(font)
        layout.set_text(content or " ", -1)
        natural_width, _ = layout.get_pixel_size()
        ed_w = int(min(max_width, max(source_width + 6, natural_width + 5, 40)))
        layout.set_width(max(1, ed_w - 4) * Pango.SCALE)
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        _, text_height = layout.get_pixel_size()
        page = self.doc[self.current_page_index]
        baseline = getattr(text_obj, 'baseline', None)
        if baseline is not None and not page.rotation and not getattr(text_obj, 'rotation', 0):
            # Put the editor's first baseline on the PDF baseline; the bbox top
            # sits higher than the TextView's ascent and made the text jump.
            ed_y = int(round(page_offset_y + baseline * self.zoom_level
                             - layout.get_baseline() / Pango.SCALE))
        ed_h = int(max(anchor_bottom - ed_y, text_height + 2, font_px * 1.2))
        self.inline_editor_widget.set_margin_start(ed_x)
        self.inline_editor_widget.set_margin_top(ed_y)
        self.inline_editor_widget.set_size_request(ed_w, ed_h)
        visual=fitz.Rect((ed_x-page_offset_x)/self.zoom_level,
                         (ed_y-page_offset_y)/self.zoom_level,
                         (ed_x+ed_w-page_offset_x)/self.zoom_level,
                         (ed_y+ed_h-page_offset_y)/self.zoom_level)
        self._inline_editor_bounds=tuple(visual*self.doc[self.current_page_index].derotation_matrix)
        self._inline_editor_wrapped_text=None
        if natural_width>ed_w-4:
            encoded=content.encode('utf-8')
            self._inline_editor_wrapped_text='\n'.join(
                encoded[line.start_index:line.start_index+line.length].decode('utf-8')
                for line in layout.get_lines_readonly())

    def on_text_format_changed(self, widget, *args):
        """Apply typography updates (font family, size, style, color, alignment) to selected text."""
        if self.font_scan_in_progress:
            return

        iter = self.font_combo.get_active_iter()
        if iter:
            self._last_font_family = self.font_store[iter][1]
        self._last_font_size = self.font_size_spin.get_value()
        self._last_is_bold = self.bold_button.get_active() if self.bold_button else False
        self._last_is_italic = self.italic_button.get_active() if self.italic_button else False
        self._last_is_strikethrough = getattr(self, 'strikethrough_button', None).get_active() if hasattr(self, 'strikethrough_button') else False
        rgba = self.color_button.get_rgba()
        self._last_color = (rgba.red, rgba.green, rgba.blue)
        
        font_family_key = self._last_font_family
        font_size = self._last_font_size
        color = self._last_color
        is_bold = self._last_is_bold
        is_italic = self._last_is_italic
        is_underline = getattr(self, 'underline_button', None).get_active() if hasattr(self, 'underline_button') else False
        is_strikethrough = getattr(self, 'strikethrough_button', None).get_active() if hasattr(self, 'strikethrough_button') else False
        align_btns = [getattr(self, 'align_left_button', None), getattr(self, 'align_center_button', None),
                      getattr(self, 'align_right_button', None), getattr(self, 'align_justify_button', None)]
        if widget in align_btns and not widget.get_active():
            def check_restore_active(deactivated_btn):
                if all(b and not b.get_active() for b in align_btns if b):
                    deactivated_btn.handler_block_by_func(self.on_text_format_changed)
                    deactivated_btn.set_active(True)
                    deactivated_btn.handler_unblock_by_func(self.on_text_format_changed)
                return False
            GLib.idle_add(check_restore_active, widget)
            return

        if widget in align_btns and widget.get_active():
            for b in align_btns:
                if b and b != widget and b.get_active():
                    b.handler_block_by_func(self.on_text_format_changed)
                    b.set_active(False)
                    b.handler_unblock_by_func(self.on_text_format_changed)

        alignment = self._get_current_alignment()
        self._last_alignment = alignment
        
        if hasattr(self, 'inline_editor_tv') and self.inline_editor_tv:
            if alignment == 'center':
                self.inline_editor_tv.set_justification(Gtk.Justification.CENTER)
            elif alignment == 'right':
                self.inline_editor_tv.set_justification(Gtk.Justification.RIGHT)
            elif alignment == 'justify':
                self.inline_editor_tv.set_justification(Gtk.Justification.FILL)
            else:
                self.inline_editor_tv.set_justification(Gtk.Justification.LEFT)
        
        if hasattr(self, 'inline_editor_tv') and self.inline_editor_tv and self.inline_editor_text_obj:
            buf = self.inline_editor_tv.get_buffer()
            # PyGObject returns () when nothing is selected, else (start, end).
            bounds = buf.get_selection_bounds()
            has_sel = len(bounds) == 2
            if has_sel:
                start_iter, end_iter = bounds
                start_char = start_iter.get_offset()
                end_char = end_iter.get_offset()
                current_text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
                target_obj = self.inline_editor_text_obj
                self._hide_inline_editor()
                target_obj.text = current_text
                spans = target_obj.split_at_range(start_char, end_char)
                
                if len(spans) > 1:
                    mid_index = 0 if start_char == 0 else 1
                    mid_span = spans[mid_index]
                    mid_span.font_family_base = font_family_key
                    mid_span.font_size = font_size
                    mid_span.color = color
                    mid_span.is_bold = is_bold
                    mid_span.is_italic = is_italic
                    mid_span.is_underline = is_underline
                    mid_span.is_strikethrough = is_strikethrough
                    mid_span.alignment = alignment
                    
                    from .undo_manager import DeleteObjectCommand, AddObjectCommand, CompositeCommand
                    commands = [DeleteObjectCommand(self, target_obj)]
                    for span in spans:
                        commands.append(AddObjectCommand(self, span))
                    
                    batch_cmd = CompositeCommand(self, commands)
                    batch_cmd.execute()
                    self.undo_manager.add_command(batch_cmd)
                    self.selected_text = mid_span
                    self.pending_format_change_obj = mid_span
                    self._update_ui_state()
                    self.pdf_view.queue_draw()
                    return

        if getattr(self, 'word_selection_mode', False) and self.selected_text and hasattr(self, 'selected_word_start_char') and hasattr(self, 'selected_word_end_char'):
            start_char = self.selected_word_start_char
            end_char = self.selected_word_end_char
            target_obj = self.selected_text
            spans = target_obj.split_at_range(start_char, end_char)
            
            if len(spans) > 1:
                mid_index = 0 if start_char == 0 else 1
                mid_span = spans[mid_index]
                if self._last_font_family: mid_span.font_family_base = self._last_font_family
                mid_span.font_size = self._last_font_size
                mid_span.is_bold = is_bold
                mid_span.is_italic = is_italic
                mid_span.is_underline = is_underline
                mid_span.is_strikethrough = is_strikethrough
                mid_span.alignment = alignment
                mid_span.color = color
                
                from .undo_manager import DeleteObjectCommand, AddObjectCommand, CompositeCommand
                commands = [DeleteObjectCommand(self, target_obj)]
                for span in spans:
                    commands.append(AddObjectCommand(self, span))
                
                batch_cmd = CompositeCommand(self, commands)
                batch_cmd.execute()
                self.undo_manager.add_command(batch_cmd)
                
                self.selected_text = mid_span
                self.pending_format_change_obj = mid_span
                self.selected_text = mid_span
                self.pending_format_change_obj = mid_span
                self.before_format_change_state = copy.deepcopy(mid_span.__dict__)
                
                self.selected_word_start_char = 0
                self.selected_word_end_char = len(mid_span.text)
                
                self.pdf_view.queue_draw()
                self._update_ui_state()
                return

        target_text = self.pending_format_change_obj or self.selected_text
        if target_text:
            if not self.pending_format_change_obj:
                self.pending_format_change_obj = target_text
                self.before_format_change_state = copy.deepcopy(target_text.__dict__)
            changed = False

            if font_family_key and self.pending_format_change_obj.font_family_base != font_family_key:
                self.pending_format_change_obj.font_family_base = font_family_key
                changed = True
            
            if self.pending_format_change_obj.font_size != font_size:
                obj = self.pending_format_change_obj
                old_size = obj.font_size
                obj.font_size = font_size
                changed = True
                # Keep the first line inside the box: the baseline's distance
                # below the top edge grows and shrinks with the font size.
                if obj.bbox and old_size and getattr(obj, 'baseline', None) is not None:
                    top = obj.bbox[1]
                    obj.baseline = top + (obj.baseline - top) * (font_size / old_size)
                if obj.bbox:
                    x1, y1, x2, y2 = obj.bbox
                    old_h = y2 - y1
                    old_w = x2 - x1
                    try:
                        _surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
                        _cr = cairo.Context(_surf)
                        _layout = PangoCairo.create_layout(_cr)
                        _fd_str = f"{obj.font_family_base} {font_size}"
                        if obj.is_bold: _fd_str += " Bold"
                        if obj.is_italic: _fd_str += " Italic"
                        _layout.set_font_description(Pango.FontDescription.from_string(_fd_str))
                        _layout.set_text(obj.text if obj.text else "Ay", -1)
                        _p_w, _p_h = _layout.get_size()
                        
                        _w = (_p_w / Pango.SCALE) * 0.75
                        _h = (_p_h / Pango.SCALE) * 0.75
                        
                        new_w = max(_w, old_w) if _w > 0 else old_w
                        new_h = _h if _h > 0 else old_h
                        obj.bbox = (x1, y1, x1 + new_w, y1 + new_h)
                    except Exception as e:
                        logger.debug(f"Error recalculating text bbox: {e}")
                        pass
                
            if self.pending_format_change_obj.is_bold != is_bold:
                self.pending_format_change_obj.is_bold = is_bold
                changed = True
            if self.pending_format_change_obj.is_italic != is_italic:
                self.pending_format_change_obj.is_italic = is_italic
                changed = True
            if getattr(self.pending_format_change_obj, 'is_underline', False) != is_underline:
                self.pending_format_change_obj.is_underline = is_underline
                changed = True
            if getattr(self.pending_format_change_obj, 'is_strikethrough', False) != is_strikethrough:
                self.pending_format_change_obj.is_strikethrough = is_strikethrough
                changed = True
            if getattr(self.pending_format_change_obj, 'alignment', 'left') != alignment:
                self.pending_format_change_obj.alignment = alignment
                changed = True

            if self.pending_format_change_obj.color != color:
                self.pending_format_change_obj.color = color
                changed = True
                
            if changed and self.pending_format_change_obj.bbox:
                obj = self.pending_format_change_obj
                x1, y1, x2, y2 = obj.bbox
                try:
                    _surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
                    _cr = cairo.Context(_surf)
                    _layout = PangoCairo.create_layout(_cr)
                    font_desc = Pango.FontDescription.from_string(obj.font_family_base)
                    if obj.is_bold: font_desc.set_weight(Pango.Weight.BOLD)
                    if obj.is_italic: font_desc.set_style(Pango.Style.ITALIC)
                    font_desc.set_absolute_size(int(obj.font_size * Pango.SCALE))
                    _layout.set_font_description(font_desc)
                    _layout.set_text(obj.text if obj.text else "Ay", -1)
                    _p_w, _p_h = _layout.get_size()
                    # Measure with the font the page is rendered with too; Pango's
                    # metrics can be narrower and the last glyph then overflowed.
                    _w = max(_p_w / Pango.SCALE, pdf_handler.text_width(obj)) + 2 + obj.font_size * 0.05
                    _h = (_p_h / Pango.SCALE)
                    if _w > 0 and _h > 0:
                        old_w = x2 - x1
                        final_w = max(_w, old_w) if getattr(obj, 'alignment', 'left') != 'left' else _w
                        obj.bbox = (x1, y1, x1 + final_w, y1 + _h)
                except Exception as e:
                    logger.debug(f"Error recalculating text bbox on format change: {e}")

            if changed:
                obj = self.pending_format_change_obj
                if self.inline_editor_widget is not None:
                    self._apply_and_hide_editor(force_apply=True)
                else:
                    new_properties = copy.deepcopy(obj.__dict__)
                    obj.__dict__.update(self.before_format_change_state)
                    command = EditObjectCommand(self, obj, self.before_format_change_state, new_properties)
                    command.execute()
                    self.undo_manager.add_command(command)
                    self.before_format_change_state = copy.deepcopy(obj.__dict__)
                    self.pdf_view.queue_draw()
                    self._update_ui_state()

    def on_text_edit_done(self, button):
        """Explicitly commit pending inline text edits and dismiss the editor."""
        self._apply_and_hide_editor(force_apply=True)
    
    def commit_pending_format_change(self):
        """Record pending text/shape style modifications into undo history."""
        tools=getattr(self,'image_tools',None)
        if tools and tools.panel and not tools.panel.committing:tools.panel.finish()
        if self.pending_format_change_obj and self.before_format_change_state:
            current_state = copy.deepcopy(self.pending_format_change_obj.__dict__)
            
            if self.before_format_change_state != current_state:
                logger.debug(_("dbg_format_change_saved"))
                command = EditObjectCommand(self, self.pending_format_change_obj, self.before_format_change_state, current_state)
                command.execute()
                self.undo_manager.add_command(command)

        self.pending_format_change_obj = None
        self.before_format_change_state = None

    def _toggle_text_bold(self, text_obj):
        """Toggle text bold."""
        if text_obj:
            self.selected_text = text_obj
            old_properties = {'is_bold': text_obj.is_bold, 'bbox': text_obj.bbox}
            new_properties = {'is_bold': not text_obj.is_bold, 'bbox': text_obj.bbox}
            command = EditObjectCommand(self, text_obj, old_properties, new_properties)
            command.execute()
            self.undo_manager.add_command(command)
            if hasattr(self, '_update_text_format_controls'):
                self._update_text_format_controls(text_obj)
            self.document_modified = True
            self.pdf_view.queue_draw()
            if hasattr(self, 'context_popover') and self.context_popover:
                self.context_popover.popdown()

    def _toggle_text_italic(self, text_obj):
        """Toggle text italic."""
        if text_obj:
            self.selected_text = text_obj
            old_properties = {'is_italic': text_obj.is_italic, 'bbox': text_obj.bbox}
            new_properties = {'is_italic': not text_obj.is_italic, 'bbox': text_obj.bbox}
            command = EditObjectCommand(self, text_obj, old_properties, new_properties)
            command.execute()
            self.undo_manager.add_command(command)
            if hasattr(self, '_update_text_format_controls'):
                self._update_text_format_controls(text_obj)
            self.document_modified = True
            self.pdf_view.queue_draw()
            if hasattr(self, 'context_popover') and self.context_popover:
                self.context_popover.popdown()

    def _toggle_text_underline(self, text_obj):
        """Toggle text underline."""
        if text_obj:
            self.selected_text = text_obj
            old_val = getattr(text_obj, 'is_underline', False)
            old_properties = {'is_underline': old_val, 'bbox': text_obj.bbox}
            new_properties = {'is_underline': not old_val, 'bbox': text_obj.bbox}
            command = EditObjectCommand(self, text_obj, old_properties, new_properties)
            command.execute()
            self.undo_manager.add_command(command)
            if hasattr(self, '_update_text_format_controls'):
                self._update_text_format_controls(text_obj)
            self.document_modified = True
            self.pdf_view.queue_draw()
            if hasattr(self, 'context_popover') and self.context_popover:
                self.context_popover.popdown()

    def _toggle_text_strikethrough(self, text_obj):
        """Toggle text strikethrough."""
        if text_obj:
            self.selected_text = text_obj
            old_val = getattr(text_obj, 'is_strikethrough', False)
            old_properties = {'is_strikethrough': old_val, 'bbox': text_obj.bbox}
            new_properties = {'is_strikethrough': not old_val, 'bbox': text_obj.bbox}
            command = EditObjectCommand(self, text_obj, old_properties, new_properties)
            command.execute()
            self.undo_manager.add_command(command)
            if hasattr(self, '_update_text_format_controls'):
                self._update_text_format_controls(text_obj)
            self.document_modified = True
            self.pdf_view.queue_draw()
            if hasattr(self, 'context_popover') and self.context_popover:
                self.context_popover.popdown()

    def _set_text_alignment(self, text_obj, new_align):
        """Set text alignment with undo/redo."""
        if text_obj:
            self.selected_text = text_obj
            old_val = getattr(text_obj, 'alignment', 'left')
            if old_val != new_align:
                old_properties = {'alignment': old_val, 'bbox': text_obj.bbox}
                new_properties = {'alignment': new_align, 'bbox': text_obj.bbox}
                command = EditObjectCommand(self, text_obj, old_properties, new_properties)
                command.execute()
                self.undo_manager.add_command(command)
                self.document_modified = True
                self.pdf_view.queue_draw()
                if hasattr(self, '_update_text_format_controls'):
                    self._update_text_format_controls(text_obj)
            if hasattr(self, 'context_popover') and self.context_popover:
                self.context_popover.popdown()
