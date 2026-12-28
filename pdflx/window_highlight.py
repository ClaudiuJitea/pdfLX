"""Text selection in View mode and highlights."""
import copy
from .undo_manager import AddObjectCommand, DeleteObjectCommand
from .i18n import _
import math
from gi.repository import Gtk
from . import pdf_handler
from .models import EditableStroke
from . import text_geometry
from . import highlight_tools
import logging
try:
    import pymupdf as fitz
except ImportError:
    import fitz

logger = logging.getLogger(__name__)


class HighlightMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _begin_highlighter_stroke(self, gesture, page_x, page_y):
        """Start a freehand pen or highlighter stroke at a visual page point."""
        unrot_px, unrot_py = self._visual_to_unrotated_page_coords(page_x, page_y)
        self.selected_stroke = None
        self.selected_text = None
        self.selected_image = None
        self.selected_shape = None
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.dragging_to_create = True
        self.drag_start_page_pos = (unrot_px, unrot_py)
        color = self.pen_color if self.tool_mode == "pen" else self.highlighter_color
        width = self.pen_width if self.tool_mode == "pen" else self.highlighter_width
        opacity = 1.0 if self.tool_mode == "pen" else self.highlighter_opacity
        self.temp_stroke = EditableStroke(
            points=[(unrot_px, unrot_py)],
            stroke_color=color,
            stroke_width=width,
            opacity=opacity,
            tool_type=self.tool_mode,
            page_number=self.current_page_index,
            is_new=True
        )
        self.pdf_view.queue_draw()

    def _on_highlight_color_changed(self, button):
        rgba = button.get_rgba()
        self.highlight_color_rgba = rgba
        self.highlighter_color = (rgba.red, rgba.green, rgba.blue)
        if self.tool_mode == "highlighter":
            self._update_stroke_format_controls(None)

    def on_highlight_clicked(self, button):
        """Add a highlight annotation over selected text or canvas selection rectangle,
        or activate freehand highlighter drawing mode if no selection exists."""
        if not self.doc or not getattr(self._active_session,'can_edit',True):
            return
        has_text_sel = False
        if self.view_mode and self.view_sel_rect:
            has_text_sel = True
        elif not self.view_mode and self.selected_text and self.selected_text.bbox:
            has_text_sel = True

        if has_text_sel:
            rgba = self.highlight_color_rgba
            color = (rgba.red, rgba.green, rgba.blue)
            
            target_rect = None
            is_visual = False
            rot = 0.0
            if self.view_mode and self.view_sel_rect:
                target_rect = self.view_sel_rect
                is_visual = True
            elif not self.view_mode and self.selected_text and self.selected_text.bbox:
                if getattr(self, 'word_selection_mode', False) and hasattr(self, 'selected_word_start_char'):
                    target_rect = text_geometry.selection_bounds(
                        self.doc, self.selected_text, self.selected_word_start_char, self.selected_word_end_char)
                else:
                    target_rect = self.selected_text.bbox
                is_visual = False
                rot = getattr(self.selected_text, 'rotation', 0.0)

            if not target_rect:
                return

            def add_highlight():
                if self.selected_text and not is_visual:
                    start = self.selected_word_start_char if getattr(self, 'word_selection_mode', False) else 0
                    end = self.selected_word_end_char if getattr(self, 'word_selection_mode', False) else len(self.selected_text.text)
                    quads = text_geometry.selection_quads(self.doc,self.selected_text,start,end)
                else:
                    page = self.doc[self.current_page_index]
                    rect = fitz.Rect(target_rect)
                    if is_visual:
                        rect = rect * page.derotation_matrix
                    visual_quads=getattr(self._active_session,'view_selection_quads',[]) if is_visual else []
                    quads=[quad*page.derotation_matrix for quad in visual_quads]
                    if not quads:
                        quads=[fitz.Rect(word[:4]).quad for word in page.get_text('words')
                               if fitz.Rect(word[:4]).intersects(rect)]
                    if not quads:
                        quads = [rect.quad]
                page = self.doc[self.current_page_index]
                highlight_tools.add(page, quads, color, self.highlighter_opacity)
                self.doc._reset_page_refs()
            success = self._mutate_document(add_highlight,allow_view=True)
            err = ''
            if success:
                pdf_handler.invalidate_page_cache(self.doc, self.current_page_index)
                self.document_modified = True
                self.view_sel_start = None
                self.view_sel_rect = None
                self.view_selected_text = ""
                self._refresh_thumbnail(self.current_page_index)
                self._update_ui_state()
                self.pdf_view.queue_draw()
            else:
                from .ui_components import show_error_dialog
                show_error_dialog(self, _("highlight_failed", err))
        else:
            if self.tool_mode == "highlighter":
                self.on_tool_selected(None,"select")
            else:
                rgba=self.highlight_color_rgba
                self.highlighter_color=(rgba.red,rgba.green,rgba.blue)
                self.on_tool_selected(None,"highlighter")

    def on_remove_highlight_clicked(self, button):
        """Erase highlights under the text selection, or toggle the highlight eraser tool."""
        if not self.doc or not getattr(self._active_session,'can_edit',True):
            return
        rects = self._highlight_selection_rects()
        if rects and self._highlights_overlap(rects):
            self._erase_highlights(rects)
            self._clear_view_selection()
        elif self.tool_mode == "erase_highlight":
            self.on_tool_selected(None, "select")
        else:
            self.on_tool_selected(None, "erase_highlight")

    def _highlight_selection_rects(self):
        """Native page rectangles covered by the current text selection."""
        if not self.doc:
            return []
        page = self.doc[self.current_page_index]
        if self.view_mode:
            quads = getattr(self._active_session, 'view_selection_quads', None) or []
            if quads:
                return [(quad * page.derotation_matrix).rect for quad in quads]
            if self.view_sel_rect:
                return [fitz.Rect(self.view_sel_rect) * page.derotation_matrix]
            return []
        text = self.selected_text
        if not text or not text.bbox:
            return []
        if getattr(self, 'word_selection_mode', False) and hasattr(self, 'selected_word_start_char'):
            quads = text_geometry.selection_quads(
                self.doc, text, self.selected_word_start_char, self.selected_word_end_char)
            if quads:
                return [quad.rect for quad in quads]
        return [fitz.Rect(text.bbox)]

    def _clear_view_selection(self):
        if self.view_mode:
            self.view_sel_start = None
            self.view_sel_rect = None
            self.view_selected_text = ""
            self._active_session.view_selection_quads = []
            self._update_ui_state()
            self.pdf_view.queue_draw()

    def _highlight_strokes(self):
        """Freehand highlighter strokes on the current page, topmost first."""
        return [stroke for stroke in reversed(getattr(self, 'editable_strokes', []))
                if stroke.page_number == self.current_page_index and stroke.points
                and getattr(stroke, 'tool_type', None) == EditableStroke.TOOL_HIGHLIGHTER]

    def _stroke_split(self, stroke, rects):
        if getattr(stroke, 'rotation', 0.0) % 360.0:
            # Rotated strokes are erased whole when touched.
            bbox = fitz.Rect(stroke.bbox)
            return [] if any(bbox.intersects(rect) for rect in rects) else None
        reach = stroke.stroke_width / 2.0
        return highlight_tools.split_stroke(stroke.points, [fitz.Rect(rect) + (0, -reach, 0, reach) for rect in rects])

    def _highlights_overlap(self, rects):
        return (highlight_tools.overlaps(self.doc, self.current_page_index, rects)
                or any(self._stroke_split(stroke, rects) is not None for stroke in self._highlight_strokes()))

    def _erase_highlight_strokes(self, rects):
        """Erase the parts of freehand highlighter strokes under ``rects``."""
        commands = []
        for stroke in self._highlight_strokes():
            runs = self._stroke_split(stroke, rects)
            if runs is None:
                continue
            commands.append(DeleteObjectCommand(self, stroke))
            for run in runs:
                piece = copy.deepcopy(stroke)
                piece.points = run
                piece.is_new = True
                piece.is_baked = True
                piece._ghost_redacted = False
                piece.recalculate_bbox()
                piece.original_bbox = None
                commands.append(AddObjectCommand(self, piece))
        if commands:
            self._run_object_commands(commands)
        return sum(isinstance(command, DeleteObjectCommand) for command in commands)

    def _erase_highlights(self, rects):
        """Undoably erase highlighted areas under native ``rects``."""
        if not self.doc or not rects:
            return 0
        page = self.current_page_index
        removed = self._erase_highlight_strokes(rects)
        # Skip no-op mutations so they do not create empty undo steps.
        if highlight_tools.overlaps(self.doc, page, rects):
            counts = []
            if self._mutate_document(lambda: counts.append(highlight_tools.erase(self.doc, page, rects)),
                                     allow_view=True):
                removed += counts[-1]
        self.status_label.set_text(_("highlight_erased") if removed else _("highlight_none_here"))
        return removed

    def _delete_highlight_at(self, page_x, page_y):
        """Delete the whole highlight under a visual page point."""
        point = fitz.Point(page_x, page_y) * self.doc[self.current_page_index].derotation_matrix
        for stroke in self._highlight_strokes():
            if highlight_tools.stroke_hit(stroke.points, stroke.stroke_width, point):
                self._run_object_commands([DeleteObjectCommand(self, stroke)])
                self.status_label.set_text(_("highlight_erased"))
                return True
        hit = highlight_tools.highlight_at(self.doc, self.current_page_index, point)
        if not hit:
            self.status_label.set_text(_("highlight_none_here"))
            return False
        page = self.current_page_index
        if self._mutate_document(lambda: highlight_tools.delete(self.doc, page, hit['xref']), allow_view=True):
            self.status_label.set_text(_("highlight_erased", 1))
            return True
        return False

    def _recolor_highlight(self, xref, color):
        page = self.current_page_index
        self._mutate_document(lambda: highlight_tools.recolor(self.doc, page, xref, color), allow_view=True)

    def _append_highlight_menu(self, box, add, page_x, page_y, include_highlight=True, include_delete=True):
        """Shared highlight section of the view and edit context menus.

        ``add(label_key, callback)`` appends a menu button and returns it.
        """
        can_edit = getattr(self._active_session, 'can_edit', True)
        rects = self._highlight_selection_rects()
        if include_highlight:
            add("menu_highlight", lambda: self.on_highlight_clicked(None)).set_sensitive(can_edit and bool(rects))
        if rects:
            def erase_selection():
                self._erase_highlights(self._highlight_selection_rects())
                self._clear_view_selection()
            erase = add("remove_highlight_tip", erase_selection)
            erase.set_sensitive(can_edit and self._highlights_overlap(rects))
        point = fitz.Point(page_x, page_y) * self.doc[self.current_page_index].derotation_matrix
        hit = highlight_tools.highlight_at(self.doc, self.current_page_index, point)
        if not hit or not can_edit:
            return
        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        row = Gtk.Box(spacing=4, halign=Gtk.Align.CENTER)
        for color in highlight_tools.COLORS:
            area = Gtk.DrawingArea(content_width=18, content_height=18)
            def draw(_area, cr, width, height, color=color):
                cr.set_source_rgb(*color)
                cr.arc(width / 2, height / 2, min(width, height) / 2 - 1, 0, 2 * math.pi)
                cr.fill_preserve()
                cr.set_source_rgba(0, 0, 0, 0.35)
                cr.set_line_width(1)
                cr.stroke()
            area.set_draw_func(draw)
            swatch = Gtk.Button(child=area, tooltip_text=_("highlight_color_tip"))
            swatch.add_css_class('flat')
            swatch.add_css_class('circular')
            if all(abs(a - b) < 0.02 for a, b in zip(color, hit['color'])):
                swatch.add_css_class('suggested-action')
            def pick(_button, color=color):
                popover = getattr(self, 'context_popover', None)
                if popover:
                    popover.popdown()
                self._recolor_highlight(hit['xref'], color)
            swatch.connect('clicked', pick)
            row.append(swatch)
        box.append(row)
        if include_delete:
            add("highlight_delete", lambda: self._delete_highlight_at(page_x, page_y))

    def _extract_word_at_position(self, text, click_pos_in_text):
        """Extract contiguous non-whitespace word and its character indices at cursor."""
        if not text or click_pos_in_text < 0 or click_pos_in_text > len(text):
            return None, 0, 0
        
        start = click_pos_in_text
        end = click_pos_in_text
        
        while start > 0 and text[start - 1] not in ' \t\n':
            start -= 1
        
        while end < len(text) and text[end] not in ' \t\n':
            end += 1
        
        return text[start:end], start, end

    def _convert_view_selection_to_editable(self):
        """Convert view selection to editable."""
        if not self.view_sel_rect or not self.view_selected_text:
            return
            
        from .models import EditableText
        from .undo_manager import AddObjectCommand
        
        x1, y1, x2, y2 = self.view_sel_rect
        new_obj = EditableText(x1, y1, self.view_selected_text, is_new=False)
        new_obj.bbox = (x1, y1, x2, y2)
        new_obj.page_number = self.current_page_index
        
        command = AddObjectCommand(self, new_obj)
        command.execute()
        self.undo_manager.add_command(command)
        self.selected_text = new_obj
        self.view_sel_rect = None
        self.view_selected_text = None
        self.word_selection_mode = False
        self.pdf_view.queue_draw()
