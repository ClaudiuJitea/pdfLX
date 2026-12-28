"""Pointer movement and clicks on the page."""
import copy
from .i18n import _
import re
from gi.repository import Gtk, Gdk
from . import pdf_handler
from .models import EditableText, BASE14_FALLBACK_MAP
from .ui_components import (
    show_error_dialog
)
from . import text_geometry
from . import highlight_tools
import logging
try:
    import pymupdf as fitz
except ImportError:
    import fitz

logger = logging.getLogger(__name__)


class PointerMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _update_cursor_for_tool(self):
        """Restore cursor based on active tool mode."""
        if self.tool_mode == 'erase_highlight':
            self.pdf_view.set_cursor(highlight_tools.eraser_cursor())
        elif self.tool_mode == 'highlighter':
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
        elif self.tool_mode == 'drag':
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name('grab'))
        elif getattr(self, 'view_mode', False):
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("text"))
        elif self.tool_mode == "select":
            self.pdf_view.set_cursor(None)
        elif self.tool_mode in ("add_text", "add_ellipse", "add_rectangle", "add_checkmark", "add_cross", "pen", "highlighter",
                                "add_shape", "add_line", "erase_highlight"):
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
        elif self.tool_mode in ("add_image", "signature"):
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("cell"))
        elif self.tool_mode == "drag":
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("move"))
        else:
            self.pdf_view.set_cursor(None)

    def _on_pointer_motion(self, controller, x, y):
        """Track last pointer position on pdf_view for focal zoom and update handle cursor."""
        self._last_pointer_pos = (x, y)
        interaction=getattr(getattr(self,'form_tools',None),'interaction',None)
        if self.tool_mode=='select' and interaction:
            page_x=(x-max(0,(self.pdf_view.get_width()-self.current_pdf_page_width)/2))/self.zoom_level
            page_y=(y-max(0,(self.pdf_view.get_height()-self.current_pdf_page_height)/2))/self.zoom_level
            handle=(interaction.drag or {}).get('handle') or interaction.handle_at(page_x,page_y)
            if handle:
                cursor='move' if handle=='move' else 'nwse-resize' if handle in ('nw','se') else 'nesw-resize' if handle in ('ne','sw') else 'ns-resize' if handle in ('n','s') else 'ew-resize'
                self.pdf_view.set_cursor(Gdk.Cursor.new_from_name(cursor));return
        if self.tool_mode == 'drag':
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name('grabbing' if getattr(self, '_pan_start', None) else 'grab'))
            return
        if self.tool_mode == 'erase_highlight':
            self.pdf_view.set_cursor(highlight_tools.eraser_cursor())
            return
        if hasattr(self,'stamp_interaction') and self.doc and self.tool_mode in ('select','stamp'):
            page_x=(x-max(0,(self.pdf_view.get_width()-self.current_pdf_page_width)/2))/self.zoom_level
            page_y=(y-max(0,(self.pdf_view.get_height()-self.current_pdf_page_height)/2))/self.zoom_level
            handle=(self.stamp_interaction.drag or {}).get('handle') or self.stamp_interaction.handle_at(page_x,page_y)
            if handle:
                cursor='crosshair' if handle=='rotate' else ('nwse-resize' if handle in ('nw','se') else 'nesw-resize')
                self.pdf_view.set_cursor(Gdk.Cursor.new_from_name(cursor))
                return
            if self.stamp_interaction.drag or self.stamp_interaction.hit_note(page_x,page_y):
                self.pdf_view.set_cursor(Gdk.Cursor.new_from_name('grabbing' if self.stamp_interaction.drag else 'grab'))
                return
            if self.view_mode:
                self._update_cursor_for_tool()
        if getattr(self, 'table_drag_state', None) is not None:
            # Keep the gesture's cursor while a table is moved or resized.
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name(
                self._handle_cursor_name(self.table_resize_handle) if self.table_resize_handle else 'move'))
            return
        if not getattr(self, 'view_mode', False) and not getattr(self, 'dragged_object', None):
            selected_obj = getattr(self, 'selected_table', None) or self.selected_text or self.selected_image or self.selected_shape or getattr(self, 'selected_stroke', None)
            if selected_obj:
                handle = self._find_resize_handle_at_pos(x, y, selected_obj)
                if handle == "rotate":
                    self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
                    return
                elif handle in ("nw", "se"):
                    self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("nwse-resize"))
                    return
                elif handle in ("ne", "sw"):
                    self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("nesw-resize"))
                    return
                elif handle in ("n", "s"):
                    self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("ns-resize"))
                    return
                elif handle in ("w", "e"):
                    self.pdf_view.set_cursor(Gdk.Cursor.new_from_name("ew-resize"))
                    return
            if self.tool_mode == 'select' and self.inline_editor_widget is None:
                page_x = (x - max(0, (self.pdf_view.get_width() - self.current_pdf_page_width) / 2)) / self.zoom_level
                page_y = (y - max(0, (self.pdf_view.get_height() - self.current_pdf_page_height) / 2)) / self.zoom_level
                if self._find_table_at_pos(page_x, page_y):
                    self.pdf_view.set_cursor(Gdk.Cursor.new_from_name('move'))
                    return
            self._update_cursor_for_tool()

    @staticmethod
    def _handle_cursor_name(handle):
        return {'nw': 'nwse-resize', 'se': 'nwse-resize', 'ne': 'nesw-resize', 'sw': 'nesw-resize',
                'n': 'ns-resize', 's': 'ns-resize', 'w': 'ew-resize', 'e': 'ew-resize'}.get(handle, 'move')


    def on_pdf_view_pressed(self, gesture, n_press, x, y):
        """Handle primary mouse button press for object selection, links, or tool starts."""
        if not self.doc or self.current_pdf_page_width == 0 or self.current_pdf_page_height == 0:
            return

        if self.tool_mode=='certificate_signature':return
        if self.tool_mode in ('measure','nodes'):return
        if self.tool_mode == 'drag':
            return

        drawing_area_width = self.pdf_view.get_allocated_width()
        drawing_area_height = self.pdf_view.get_allocated_height()
        page_offset_x = max(0, (drawing_area_width - self.current_pdf_page_width) / 2)
        page_offset_y = max(0, (drawing_area_height - self.current_pdf_page_height) / 2)

        page_x_unzoomed = (x - page_offset_x) / self.zoom_level
        page_y_unzoomed = (y - page_offset_y) / self.zoom_level

        interaction=getattr(getattr(self,'form_tools',None),'interaction',None)
        if self.tool_mode=='select' and interaction and interaction.handle_at(page_x_unzoomed,page_y_unzoomed):return
        if self.tool_mode == 'select':
            from .document_tools import form_field_at_point
            point=fitz.Point(page_x_unzoomed,page_y_unzoomed)*self.doc[self.current_page_index].derotation_matrix
            field=form_field_at_point(self.doc,self.current_page_index,point)
            if field:
                self._apply_and_hide_editor()
                state=gesture.get_current_event_state() if gesture and hasattr(gesture,'get_current_event_state') else 0
                extend=bool(state & (Gdk.ModifierType.SHIFT_MASK|Gdk.ModifierType.CONTROL_MASK))
                self.form_tools.click_field(field,extend=extend)
                return
        if interaction:interaction.selected=None

        if self.tool_mode in ('select','drag','stamp') and hasattr(self,'stamp_interaction'):
            if self.stamp_interaction.handle_at(page_x_unzoomed,page_y_unzoomed):
                return
        if not self.view_mode and self.inline_editor_widget is None and self.selected_text:
            if self._find_resize_handle_at_pos(x,y,self.selected_text):
                return
        if hasattr(self,'form_tools') and not self.form_tools.finish_inline():return
        if self.view_mode and n_press==2:
            self.view_sel_rect=None
            self.view_sel_start=None
            self.document_tools.close_note_bubble()
            self._toggle_fullscreen()
            if gesture:gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.pdf_view.queue_draw()
            return
        if self.tool_mode == 'erase_highlight' or (self.view_mode and self.tool_mode == 'highlighter'):
            # Clicks and drags are resolved by the drag gesture.
            return
        if self.tool_mode == 'sticky_note' and not self.view_mode:
            self.document_tools.place_note(page_x_unzoomed,page_y_unzoomed)
            return
        if self.tool_mode == 'stamp' and not self.view_mode:
            note=self.stamp_interaction.hit(page_x_unzoomed,page_y_unzoomed)
            if note:
                self.stamp_interaction.select(note)
                if n_press==2:
                    self.document_tools.stamp(note)
                return
            self.document_tools.place_stamp(page_x_unzoomed,page_y_unzoomed)
            return
        if self.tool_mode in ('select','drag') or self.view_mode:
            from .document_tools import note_at_point
            point=fitz.Point(page_x_unzoomed,page_y_unzoomed)*self.doc[self.current_page_index].derotation_matrix
            note=note_at_point(self.doc,self.current_page_index,point,include_stamps=True)
            if note:
                self._apply_and_hide_editor()
                if note['kind']=='Stamp' and not self.view_mode:
                    self.stamp_interaction.select(note)
                    if n_press==2:
                        self.document_tools.stamp(note)
                elif (self.tool_mode=='select' and hasattr(self,'stamp_interaction')
                      and self.stamp_interaction.movable(note)):
                    # The drag gesture moves the note, or opens it on a plain click.
                    self.stamp_interaction.select(note)
                else:
                    self.document_tools.open_note_bubble(note)
                return

        if hasattr(self,'stamp_interaction'):
            self.stamp_interaction.cancel()

        modifiers = Gtk.EventController.get_current_event_state(gesture)
        ctrl_pressed = bool(modifiers & Gdk.ModifierType.CONTROL_MASK)

        clicked_text = self._find_text_at_pos(page_x_unzoomed, page_y_unzoomed)
        
        if ctrl_pressed and clicked_text and clicked_text.is_link:
            import webbrowser
            match = re.search(r'https?://[^\s]+', clicked_text.text)
            if match:
                webbrowser.open(match.group(0))
            return

        if self.tool_mode == "signature" and not self.view_mode:
            if (0 <= page_x_unzoomed < self.current_pdf_page_width / self.zoom_level and
                    0 <= page_y_unzoomed < self.current_pdf_page_height / self.zoom_level):
                self._place_visible_signature(page_x_unzoomed, page_y_unzoomed)
            return

        if self.view_mode:
            self.pdf_view.grab_focus()
            if n_press == 1:
                self.view_sel_start=(page_x_unzoomed,page_y_unzoomed)
                self._active_session.view_selection_quads=[]
                clicked_block = pdf_handler.get_block_at_pos(self.doc, self.current_page_index, (page_x_unzoomed, page_y_unzoomed))
                if clicked_block:
                    self.view_sel_rect = clicked_block['bbox']
                    self.view_selected_text = clicked_block['text']
                    self.word_selection_mode = False
                else:
                    self.view_sel_rect = None
                    self.view_selected_text = ""
                    self.word_selection_mode = False
                self.pdf_view.queue_draw()
                self._update_ui_state()
            return

        if self.font_scan_in_progress:
            show_error_dialog(self, _("err_fonts_scanning_msg"), _("err_fonts_scanning_title"))
            return

        drawing_area_width = self.pdf_view.get_allocated_width()
        drawing_area_height = self.pdf_view.get_allocated_height()

        page_w_zoomed = self.current_pdf_page_width
        page_h_zoomed = self.current_pdf_page_height

        page_offset_x = max(0, (drawing_area_width - page_w_zoomed) / 2)
        page_offset_y = max(0, (drawing_area_height - page_h_zoomed) / 2)

        click_x_on_page_zoomed = x - page_offset_x
        click_y_on_page_zoomed = y - page_offset_y

        is_on_page = (0 <= click_x_on_page_zoomed < page_w_zoomed and
                    0 <= click_y_on_page_zoomed < page_h_zoomed)
        
        self.commit_pending_format_change()

        if self.tool_mode == "select" and n_press == 1 and self._extends_selection(gesture):
            # Shift/Ctrl+click toggles one object; on empty space the selection box extends it.
            self._toggle_object_selection(page_x_unzoomed, page_y_unzoomed)
            return

        if self.tool_mode in ("select", "drag"):
            table = getattr(self, 'selected_table', None)
            handle = self._find_resize_handle_at_pos(x, y, table) if table else None
            if handle or self._group_member_at(table, page_x_unzoomed, page_y_unzoomed):
                pass
            else:
                table = self._find_table_at_pos(page_x_unzoomed, page_y_unzoomed)
            if table and n_press == 1:
                if self.inline_editor_widget is not None:
                    self._apply_and_hide_editor()
                self._select_table(table)
                return
            if table and n_press > 1:
                # A double-click edits the cell: drop the drag its second press started.
                self._cancel_table_drag()
            self.selected_table = None
            if table and n_press > 1 and clicked_text:
                self.selected_text = clicked_text
                self.selected_image = self.selected_shape = self.selected_stroke = None
                self._show_inline_editor(clicked_text, click_x=x, click_y=y)
                return

        if not is_on_page:
            if self.inline_editor_widget is not None:
                self._apply_and_hide_editor()
            self.selected_text = None
            self.selected_image = None
            self.pdf_view.queue_draw()
            self._update_ui_state()
            return

        page_x_unzoomed = click_x_on_page_zoomed / self.zoom_level
        page_y_unzoomed = click_y_on_page_zoomed / self.zoom_level


        if self.tool_mode == "select":
            if self.inline_editor_widget is not None:
                self._apply_and_hide_editor()

            clicked_image = self._find_image_at_pos(page_x_unzoomed, page_y_unzoomed)
            clicked_text = self._find_text_at_pos(page_x_unzoomed, page_y_unzoomed)
            clicked_shape = self._find_shape_at_pos(page_x_unzoomed, page_y_unzoomed)
            clicked_stroke = self._find_stroke_at_pos(page_x_unzoomed, page_y_unzoomed)

            if clicked_image:
                self.selected_image = clicked_image
                self.selected_text = None
                self.selected_shape = None
                self.selected_stroke = None
            elif clicked_text:
                self.selected_image = None
                self.selected_shape = None
                self.selected_stroke = None
                if clicked_text == self.selected_text and n_press > 1:
                    self._show_inline_editor(clicked_text, click_x=x, click_y=y)
                else:
                    self.selected_text = clicked_text
                    self.word_selection_mode = False
                    self.pending_format_change_obj = self.selected_text
                if self.selected_text:
                    self.pending_format_change_obj = self.selected_text
                    self.before_format_change_state = copy.deepcopy(self.selected_text.__dict__)
                    self._update_text_format_controls(self.selected_text)
            elif clicked_shape:
                self.selected_shape = clicked_shape
                self.selected_text = None
                self.selected_image = None
                self.selected_stroke = None
            elif clicked_stroke:
                self.selected_stroke = clicked_stroke
                self.selected_shape = None
                self.selected_text = None
                self.selected_image = None
                self._update_stroke_format_controls(self.selected_stroke)
            else:
                self.selected_text = None
                self.selected_image = None
                self.selected_shape = None
                self.selected_stroke = None

            self.pdf_view.queue_draw()
            self._update_ui_state()

        elif self.tool_mode == "add_text":
            if self.inline_editor_widget is not None:
                self._apply_and_hide_editor()
                return

            font_fam_display, font_pdf_name, font_size, color, is_bold, is_italic, is_underline, is_strikethrough, alignment = self._get_current_format_settings()
            if self._last_font_family is not None:
                font_fam_display = self._last_font_family
                font_size = self._last_font_size
                is_bold = self._last_is_bold
                is_italic = self._last_is_italic
                is_underline = getattr(self, 'underline_button', None).get_active() if hasattr(self, 'underline_button') else False
                is_strikethrough = getattr(self, 'strikethrough_button', None).get_active() if hasattr(self, 'strikethrough_button') else False
                alignment = self._get_current_alignment()
                color = self._last_color
            unrot_x, unrot_y = self._visual_to_unrotated_page_coords(page_x_unzoomed, page_y_unzoomed)
            baseline_y_unzoomed = unrot_y + (font_size * 0.9)

            target_family_key = font_fam_display
            target_base14 = 'helv'
            iter = self.font_combo.get_active_iter()
            if iter:
                model_key = self.font_store[iter][1]
                normalized_for_base14 = re.sub(r'[^a-zA-Z0-9]', '', model_key).lower()
                for name_key, base14_val in BASE14_FALLBACK_MAP.items():
                    if name_key in normalized_for_base14:
                        target_base14 = base14_val
                        break

            new_text_obj = EditableText(
                x=unrot_x,
                y=unrot_y,
                text=_("default_new_text"),
                font_size=font_size,
                color=color,
                is_new=True,
                baseline=baseline_y_unzoomed
            )
            new_text_obj.font_family_base = target_family_key
            new_text_obj.font_family_original = _("font_user_added", target_family_key)
            new_text_obj.is_bold = is_bold
            new_text_obj.is_italic = is_italic
            new_text_obj.is_underline = is_underline
            new_text_obj.is_strikethrough = is_strikethrough
            new_text_obj.alignment = alignment
            new_text_obj.pdf_fontname_base14 = target_base14
            new_text_obj.page_number = self.current_page_index

            self.selected_text = new_text_obj
            self.selected_image = None
            self._update_text_format_controls(self.selected_text)
            self._show_inline_editor(new_text_obj, click_x=x, click_y=y)
            self._update_ui_state()

        elif self.tool_mode == "add_image":
            # patched
            pass

        elif self.tool_mode == "add_ellipse":
            # patched
            pass

        elif self.tool_mode == "add_rectangle":
            # patched
            pass

    def _on_middle_click(self, gesture, n_press, x, y):
        """Handle middle-click gesture to quickly select words or jump to links."""
        if not self.doc:
            return
        
        drawing_area_width = self.pdf_view.get_allocated_width()
        drawing_area_height = self.pdf_view.get_allocated_height()
        page_offset_x = max(0, (drawing_area_width - self.current_pdf_page_width) / 2)
        page_offset_y = max(0, (drawing_area_height - self.current_pdf_page_height) / 2)
        click_x_zoomed = x - page_offset_x
        click_y_zoomed = y - page_offset_y
        page_x = click_x_zoomed / self.zoom_level
        page_y = click_y_zoomed / self.zoom_level
        
        if self.view_mode:
            clicked_word = pdf_handler.get_word_at_pos(self.doc, self.current_page_index, (page_x, page_y))
            if clicked_word:
                self.selected_word = clicked_word['text']
                self.view_selected_text=clicked_word['text']
                self._active_session.view_selection_quads=[]
                self.pdf_view.grab_focus()
                self.view_sel_rect = clicked_word['bbox']
                self.word_selection_mode = True
                self.pdf_view.queue_draw()
                self._update_ui_state()
        else:
            clicked_text = self._find_text_at_pos(page_x, page_y)
            if clicked_text:
                self.selected_text = clicked_text
                pdf_word = pdf_handler.get_word_at_pos(self.doc, self.current_page_index, (page_x, page_y))
                if pdf_word:
                    self.selected_word = pdf_word['text']
                    idx = clicked_text.text.find(self.selected_word)
                    if idx != -1:
                        self.selected_word_start_char = idx
                        self.selected_word_end_char = idx + len(self.selected_word)
                        self.word_selection_mode = True
                        self.pending_format_change_obj = clicked_text
                        self.before_format_change_state = copy.deepcopy(clicked_text.__dict__)
                        self.pdf_view.queue_draw()
                        self._update_ui_state()
                else:
                    unrot_x, unrot_y = self._visual_to_unrotated_page_coords(page_x, page_y)
                    rot = getattr(clicked_text, 'rotation', 0.0) % 360.0
                    ux, uy = self._visual_to_unrotated_page_coords(page_x,page_y)
                    approx_char_pos = text_geometry.character_at_point(self.doc,clicked_text,ux,uy)

                    word, start_pos, end_pos = self._extract_word_at_position(clicked_text.text, approx_char_pos)
                    if word:
                        self.selected_word = word
                        self.selected_word_start_char = start_pos
                        self.selected_word_end_char = end_pos
                        self.word_selection_mode = True
                        self.pending_format_change_obj = clicked_text
                        self.before_format_change_state = copy.deepcopy(clicked_text.__dict__)
                        self.pdf_view.queue_draw()
                        self._update_ui_state()
