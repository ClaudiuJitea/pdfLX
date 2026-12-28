"""Dragging on the page: drawing, moving, resizing, and rotating objects."""
import copy
from .undo_manager import EditObjectCommand, AddObjectCommand, EditTableCommand, CompositeCommand, RotateObjectCommand
from .i18n import _
import math
from gi.repository import Gtk, Gdk
from . import pdf_handler
from .models import EditableText, EditableImage, EditableShape, EditableStroke
from .ui_components import (
    show_error_dialog, show_open_file_dialog
)
from .object_group import ObjectGroup
import logging
try:
    import pymupdf as fitz
except ImportError:
    import fitz

logger = logging.getLogger(__name__)

# Screen pixels the pointer must travel before a press on an object becomes a drag.
DRAG_THRESHOLD = 5.0


class DragMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _update_table_drag(self, offset_x, offset_y, keep_ratio=False):
        # The gesture owns its table; the selection may change mid-drag (double-click).
        table = self.table_drag_table
        x0, y0, x1, y1 = self.table_drag_bbox
        dx, dy = self._visual_to_unrotated_delta(offset_x/self.zoom_level, offset_y/self.zoom_level)
        handle = self.table_resize_handle
        # Keep the table on the page (unrotated page coordinates).
        page = self.doc[table.page_number].cropbox
        page_w, page_h = page.width, page.height
        if handle:
            width, height = x1-x0, y1-y0
            sx = (width + (dx if 'e' in handle else -dx))/width if 'e' in handle or 'w' in handle else 1
            sy = (height + (dy if 's' in handle else -dy))/height if 's' in handle or 'n' in handle else 1
            max_sx = ((page_w-x0) if 'e' in handle else x1)/width if 'e' in handle or 'w' in handle else float('inf')
            max_sy = ((page_h-y0) if 's' in handle else y1)/height if 's' in handle or 'n' in handle else float('inf')
            # Corners resize freely; with Shift they keep the table's proportions.
            if len(handle) == 2 and keep_ratio:
                scale = sx if abs(sx-1) >= abs(sy-1) else sy
                sx = sy = max(min(scale, max_sx, max_sy), 10/min(width, height))
            else:
                sx = max(min(sx, max_sx), 10/width) if max_sx != float('inf') else 1
                sy = max(min(sy, max_sy), 10/height) if max_sy != float('inf') else 1
            nx0 = x1-width*sx if 'w' in handle else x0
            ny0 = y1-height*sy if 'n' in handle else y0
            bounds = (nx0, ny0, nx0+width*sx, ny0+height*sy)
        else:
            # Tables larger than the page keep their position on that axis.
            if x1-x0 <= page_w:
                dx = min(max(dx, -x0), page_w-x1)
            if y1-y0 <= page_h:
                dy = min(max(dy, -y0), page_h-y1)
            bounds = (x0+dx, y0+dy, x1+dx, y1+dy)
        table.transform(self.table_drag_state, self.table_drag_bbox, bounds)
        self.pdf_view.queue_draw()

    def on_drag_begin(self, gesture, start_x, start_y):
        """Initiate canvas drag gesture for selection, movement, resizing, or freehand drawing."""
        if not self.doc:
            return
        self._form_drag_active=False
        self._form_handle_drag=False
        self._drag_moved=False
        if self.tool_mode == 'drag':
            self._pan_start = (self.pdf_scroll.get_hadjustment().get_value(),
                               self.pdf_scroll.get_vadjustment().get_value())
            event = gesture.get_current_event() if hasattr(gesture, 'get_current_event') else None
            position = event.get_position() if event else None
            self._pan_pointer = position[1:] if position and position[0] else None
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.pdf_view.set_cursor(Gdk.Cursor.new_from_name('grabbing'))
            return

        page_w, page_h = self.current_pdf_page_width, self.current_pdf_page_height
        page_offset_x = max(0, (self.pdf_view.get_allocated_width() - page_w) / 2)
        page_offset_y = max(0, (self.pdf_view.get_allocated_height() - page_h) / 2)

        page_x = (start_x - page_offset_x) / self.zoom_level
        page_y = (start_y - page_offset_y) / self.zoom_level

        if self.tool_mode=='measure' and hasattr(self,'measure_tool'):
            state=gesture.get_current_event_state() if hasattr(gesture,'get_current_event_state') else 0
            self.measure_tool.begin(page_x,page_y,area=bool(state & Gdk.ModifierType.CONTROL_MASK))
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            return
        if self.tool_mode=='nodes' and getattr(self,'node_tool',None):
            state=gesture.get_current_event_state() if hasattr(gesture,'get_current_event_state') else 0
            self.node_tool.begin(page_x,page_y,state or Gdk.ModifierType(0))
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            return

        if self.tool_mode=='select' and hasattr(self,'form_tools'):
            interaction=getattr(self.form_tools,'interaction',None)
            if interaction and interaction.begin(page_x,page_y):
                self._form_handle_drag=True
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                return
            from .document_tools import form_field_at_point
            point=fitz.Point(page_x,page_y)*self.doc[self.current_page_index].derotation_matrix
            if form_field_at_point(self.doc,self.current_page_index,point):
                self._form_drag_active=True
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                return
        if self.tool_mode == 'erase_highlight':
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._erase_drag = [(page_x, page_y), (page_x, page_y)]
            return
        if self.view_mode and self.tool_mode == 'select' and self.stamp_interaction.begin(page_x, page_y):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            return
        if self.view_mode and self.tool_mode == 'highlighter':
            if getattr(self._active_session, 'can_edit', True):
                self._begin_highlighter_stroke(gesture, page_x, page_y)
            return
        if self.view_mode:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.view_drag_active = True
            self.view_sel_start = (page_x, page_y)
            from .reader_selection import characters
            self._view_selection_chars=characters(self.doc[self.current_page_index])
            self.pdf_view.grab_focus()
            self.pdf_view.queue_draw()
            return

        if self.tool_mode=='certificate_signature':
            placement=getattr(self,'_certificate_placement',None)
            if placement and placement.begin(page_x,page_y):gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            return
        if self.tool_mode in ('form_create','form_reposition'):
            if self.form_tools.begin_drag(page_x,page_y):
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            return
        if self.tool_mode in ('select','drag','stamp') and hasattr(self,'stamp_interaction'):
            if self.stamp_interaction.begin(page_x,page_y):
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                return
        if self.tool_mode=='select':
            from .document_tools import form_field_at_point
            native=fitz.Point(page_x,page_y)*self.doc[self.current_page_index].derotation_matrix
            if form_field_at_point(self.doc,self.current_page_index,native):
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                return
        extend = self.tool_mode == 'select' and self._extends_selection(gesture)
        if extend and not self._group_member_at(getattr(self, 'selected_table', None), page_x, page_y):
            if self._object_at_pos(page_x, page_y) is not None:
                # Shift/Ctrl+click toggles the object; it must not start moving it.
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                return
            self._begin_selection_box(gesture, page_x, page_y, extend=True)
            return
        if self.tool_mode in ("select", "drag") and self.inline_editor_widget is None:
            table = getattr(self, 'selected_table', None)
            handle = self._find_resize_handle_at_pos(start_x, start_y, table) if table else None
            if not (handle or self._group_member_at(table, page_x, page_y)):
                table = self._find_table_at_pos(page_x, page_y)
            if table:
                self.commit_pending_format_change()
                self._select_table(table)
                self.table_drag_state = [copy.deepcopy(obj.__dict__) for obj in table.objects]
                self.table_drag_table = table
                self.table_drag_bbox = table.bbox
                if isinstance(table, ObjectGroup):
                    # Members keep their place on the page; their outlines follow the pointer.
                    self.table_resize_handle = handle
                    if hasattr(self.pdf_view, 'set_cursor'):
                        self.pdf_view.set_cursor(Gdk.Cursor.new_from_name(self._handle_cursor_name(handle) if handle else 'move'))
                    gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                    return
                self._table_preview_doc = fitz.open(stream=self.doc.tobytes(), filetype='pdf')
                key = (id(self.doc), table.page_number)
                pdf_handler._page_snapshots[id(self._table_preview_doc), table.page_number] = pdf_handler._page_snapshots[key]
                pdf_handler._page_original_links[id(self._table_preview_doc), table.page_number] = copy.deepcopy(pdf_handler._page_original_links.get(key, []))
                others = [[obj for obj in group if obj not in table.objects]
                          for group in (self.editable_texts, self.editable_shapes, self.editable_images, self.editable_strokes)]
                success, error = pdf_handler.rebuild_page(self._table_preview_doc, table.page_number, *others[:3], all_strokes=others[3])
                if not success:
                    self._clear_table_preview()
                    self._report_command_error(error)
                    return
                self.table_resize_handle = handle
                if hasattr(self.pdf_view, 'set_cursor'):
                    self.pdf_view.set_cursor(Gdk.Cursor.new_from_name(self._handle_cursor_name(handle) if handle else 'move'))
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                return
            self.selected_table = None

        # Allow direct resize handle interaction on already selected objects regardless of active tool
        self.commit_pending_format_change()
        selected_obj = self.selected_text or self.selected_image or self.selected_shape or getattr(self, 'selected_stroke', None)
        if selected_obj:
            resize_handle = self._find_resize_handle_at_pos(start_x, start_y, selected_obj)
            if resize_handle:
                self.resize_handle = resize_handle
                self.resize_start_bbox = selected_obj.bbox
                self.dragged_object = selected_obj
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                self.drag_start_pos = (start_x, start_y)
                self.drag_begin_state = copy.deepcopy(selected_obj.__dict__)

                if resize_handle == "rotate":
                    x1, y1, x2, y2 = selected_obj.bbox
                    unrot_cx = (x1 + x2) / 2.0
                    unrot_cy = (y1 + y2) / 2.0
                    vis_cx, vis_cy = self._unrotated_to_visual_page_coords(unrot_cx, unrot_cy)
                    cx = page_offset_x + vis_cx * self.zoom_level
                    cy = page_offset_y + vis_cy * self.zoom_level
                    self.rotate_center = (cx, cy)
                    self.rotate_start_angle = getattr(selected_obj, 'rotation', 0.0) % 360.0
                    start_dx = start_x - cx
                    start_dy = start_y - cy
                    self.rotate_pointer_start_angle = math.degrees(math.atan2(start_dy, start_dx))
                return

        unrot_px, unrot_py = self._visual_to_unrotated_page_coords(page_x, page_y)

        if self.tool_mode in ("pen", "highlighter"):
            self._begin_highlighter_stroke(gesture, page_x, page_y)
            return
        elif self.tool_mode == "add_shape":
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.dragging_to_create = True
            self.drag_start_page_pos = (unrot_px, unrot_py)
            self.temp_shape = self.shape_tools.new_shape((unrot_px, unrot_py, unrot_px, unrot_py))
            return
        elif self.tool_mode == "add_line":
            self.selected_stroke = self.selected_text = self.selected_image = self.selected_shape = None
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.dragging_to_create = True
            self.drag_start_page_pos = (unrot_px, unrot_py)
            self.temp_stroke = self.shape_tools.new_line(unrot_px, unrot_py)
            self.pdf_view.queue_draw()
            return
        elif self.tool_mode == "add_ellipse":
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.dragging_to_create = True
            self.drag_start_page_pos = (unrot_px, unrot_py)
            self.temp_shape = EditableShape(
                shape_type=EditableShape.SHAPE_ELLIPSE,
                bbox=(unrot_px, unrot_py, unrot_px, unrot_py),
                fill_color=self.next_shape_fill,
                stroke_color=self.next_shape_stroke,
                stroke_width=self.next_shape_stroke_width,
                page_number=self.current_page_index,
                is_new=True,
                is_transparent=self.next_shape_transparent
            )
            return
        elif self.tool_mode == "add_rectangle":
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.dragging_to_create = True
            self.drag_start_page_pos = (unrot_px, unrot_py)
            self.temp_shape = EditableShape(
                shape_type=EditableShape.SHAPE_RECTANGLE,
                bbox=(unrot_px, unrot_py, unrot_px, unrot_py),
                fill_color=self.next_shape_fill,
                stroke_color=self.next_shape_stroke,
                stroke_width=self.next_shape_stroke_width,
                page_number=self.current_page_index,
                is_new=True,
                is_transparent=self.next_shape_transparent
            )
            return
        elif self.tool_mode == "add_checkmark":
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.dragging_to_create = True
            self.drag_start_page_pos = (unrot_px, unrot_py)
            color = self.next_shape_stroke if hasattr(self, 'next_shape_stroke') else (0.1, 0.65, 0.25)
            width = max(getattr(self, 'next_shape_stroke_width', 2.5), 2.0)
            self.temp_shape = EditableShape(
                shape_type=EditableShape.SHAPE_CHECKMARK,
                bbox=(unrot_px, unrot_py, unrot_px, unrot_py),
                fill_color=(1, 1, 1),
                stroke_color=color,
                stroke_width=width,
                page_number=self.current_page_index,
                is_new=True,
                is_transparent=True
            )
            return
        elif self.tool_mode == "add_cross":
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.dragging_to_create = True
            self.drag_start_page_pos = (unrot_px, unrot_py)
            color = self.next_shape_stroke if hasattr(self, 'next_shape_stroke') else (0.85, 0.15, 0.15)
            width = max(getattr(self, 'next_shape_stroke_width', 2.5), 2.0)
            self.temp_shape = EditableShape(
                shape_type=EditableShape.SHAPE_CROSS,
                bbox=(unrot_px, unrot_py, unrot_px, unrot_py),
                fill_color=(1, 1, 1),
                stroke_color=color,
                stroke_width=width,
                page_number=self.current_page_index,
                is_new=True,
                is_transparent=True
            )
            return
        elif self.tool_mode == "add_image":
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.dragging_to_create = True
            self.drag_start_page_pos = (unrot_px, unrot_py)
            self.temp_image_bbox = (unrot_px, unrot_py, unrot_px, unrot_py)
            return

        if self.tool_mode in ("select", "drag"):
            self.dragged_object = self._find_image_at_pos(page_x, page_y) or self._find_text_at_pos(page_x, page_y) or self._find_shape_at_pos(page_x, page_y) or self._find_stroke_at_pos(page_x, page_y)
            if not self.dragged_object:
                if self.tool_mode == 'select' and self.inline_editor_widget is None:
                    self._begin_selection_box(gesture, page_x, page_y)
                    return
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                return
        else:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return

        if self.dragged_object:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.drag_start_pos = (start_x, start_y)
            self.drag_begin_state = copy.deepcopy(self.dragged_object.__dict__)

        if self.dragged_object:
            if not hasattr(self.dragged_object, 'original_bbox') or not self.dragged_object.original_bbox:
                self.dragged_object.original_bbox = self.dragged_object.bbox
            if not hasattr(self.dragged_object, 'original_baseline') or self.dragged_object.original_baseline is None:
                self.dragged_object.original_baseline = getattr(self.dragged_object, 'baseline', None)

            x1, y1, _, _ = self.dragged_object.bbox
            self.drag_object_start_pos = (x1, y1)
        else:
            gesture.set_state(Gtk.EventSequenceState.DENIED)

    def _commit_group_edit(self, table, old_states, new_states):
        """Record a table or multiple selection transform as one undo step."""
        if isinstance(table, ObjectGroup) and not all(
                getattr(obj, 'is_new', False) or getattr(obj, '_ghost_redacted', False)
                for obj in table.objects):
            # Original page content must be erased from where it was, one object at a time.
            command = CompositeCommand(self, [EditObjectCommand(self, obj, old, new)
                                              for obj, old, new in zip(table.objects, old_states, new_states)])
        else:
            command = EditTableCommand(self, table.objects, old_states, new_states)
        command.execute()
        self.undo_manager.add_command(command)

    def _begin_selection_box(self, gesture, page_x, page_y, extend=False):
        """Drag on empty page space to select every object inside the box."""
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._selection_box = [(page_x, page_y), (page_x, page_y),
                               self._selected_objects() if extend else []]

    def _finish_selection_box(self, moved):
        (sx, sy), (ex, ey), kept = self._selection_box
        self._selection_box = None
        if moved:
            corners = [self._visual_to_unrotated_page_coords(x, y) for x, y in ((sx, sy), (ex, ey))]
            rect = fitz.Rect(corners[0], corners[1]).normalize()
            self._set_object_selection(kept + self._objects_in_rect(rect))
        self.pdf_view.queue_draw()

    def on_drag_update(self, gesture, offset_x, offset_y):
        """Update canvas interaction during drag (move/resize objects, text select, or draw strokes)."""
        if getattr(self,'_form_handle_drag',False):
            self.form_tools.interaction.update(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        if getattr(self,'_form_drag_active',False):return
        if self.tool_mode=='measure' and hasattr(self,'measure_tool'):
            self.measure_tool.update(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        if self.tool_mode=='nodes' and getattr(self,'node_tool',None):
            self.node_tool.update(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        if self.tool_mode=='certificate_signature':
            placement=getattr(self,'_certificate_placement',None)
            if placement:placement.update(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        if getattr(self, '_pan_start', None) is not None:
            event = gesture.get_current_event() if hasattr(gesture, 'get_current_event') else None
            position = event.get_position() if event else None
            if position and position[0] and self._pan_pointer is not None:
                # Surface coordinates stay stable while the canvas scrolls beneath the pointer.
                offset_x = position[1]-self._pan_pointer[0]
                offset_y = position[2]-self._pan_pointer[1]
            x, y = self._pan_start
            for adjustment, value in ((self.pdf_scroll.get_hadjustment(), x-offset_x),
                                      (self.pdf_scroll.get_vadjustment(), y-offset_y)):
                maximum = max(adjustment.get_lower(), adjustment.get_upper()-adjustment.get_page_size())
                adjustment.set_value(max(adjustment.get_lower(), min(maximum, value)))
            return
        if hasattr(self,'stamp_interaction') and self.stamp_interaction.drag:
            self.stamp_interaction.update(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        if getattr(self, '_selection_box', None):
            (sx, sy), _end, _kept = self._selection_box
            self._selection_box[1] = (sx + offset_x / self.zoom_level, sy + offset_y / self.zoom_level)
            self.pdf_view.queue_draw()
            return
        if getattr(self, '_erase_drag', None):
            (sx, sy), _end = self._erase_drag
            self._erase_drag[1] = (sx + offset_x / self.zoom_level, sy + offset_y / self.zoom_level)
            self.pdf_view.queue_draw()
            return
        if self.view_mode and self.dragging_to_create and getattr(self, 'temp_stroke', None) is not None:
            delta_x, delta_y = self._visual_to_unrotated_delta(offset_x / self.zoom_level, offset_y / self.zoom_level)
            start_x, start_y = self.drag_start_page_pos
            self.temp_stroke.add_point(start_x + delta_x, start_y + delta_y)
            self.pdf_view.queue_draw()
            return
        if self.view_mode:
            if self.view_sel_start and self.view_drag_active:
                sx, sy = self.view_sel_start
                dx = offset_x / self.zoom_level
                dy = offset_y / self.zoom_level
                cx = sx + dx
                cy = sy + dy
                from .reader_selection import select
                text,bounds,quads=select(self._view_selection_chars,(sx,sy),(cx,cy))
                self.view_selected_text=text
                self.view_sel_rect=bounds
                self._active_session.view_selection_quads=quads
                self.pdf_view.queue_draw()
            return

        if self.tool_mode in ('form_create','form_reposition') and getattr(self.form_tools,'drag_start',None):
            self.form_tools.update_drag(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        if self.inline_editor_widget is not None:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
            
        if self.dragging_to_create:
            delta_x, delta_y = self._visual_to_unrotated_delta(offset_x / self.zoom_level, offset_y / self.zoom_level)
            if getattr(self, 'temp_stroke', None) is not None:
                start_x, start_y = self.drag_start_page_pos
                current_x = start_x + delta_x
                current_y = start_y + delta_y
                if getattr(self.temp_stroke, 'tool_type', None) == 'line':
                    state = gesture.get_current_event_state() if hasattr(gesture, 'get_current_event_state') else 0
                    end = self.shape_tools.line_end((start_x, start_y), (current_x, current_y),
                                                    bool(state & Gdk.ModifierType.SHIFT_MASK))
                    self.temp_stroke.points = [(start_x, start_y), end]
                    self.temp_stroke.recalculate_bbox()
                    self.pdf_view.queue_draw()
                    return
                self.temp_stroke.add_point(current_x, current_y)
                self.pdf_view.queue_draw()
                return
            if self.temp_image_bbox is not None:
                start_x, start_y = self.drag_start_page_pos
                current_x = start_x + delta_x
                current_y = start_y + delta_y
                
                x1 = min(start_x, current_x)
                y1 = min(start_y, current_y)
                x2 = max(start_x, current_x)
                y2 = max(start_y, current_y)
                
                if x2 - x1 < 20:
                    x2 = x1 + 20
                if y2 - y1 < 20:
                    y2 = y1 + 20
                    
                self.temp_image_bbox = (x1, y1, x2, y2)
                self.pdf_view.queue_draw()
                return
            if self.temp_shape:
                start_x, start_y = self.drag_start_page_pos
                current_x = start_x + delta_x
                current_y = start_y + delta_y
                
                x1 = min(start_x, current_x)
                y1 = min(start_y, current_y)
                x2 = max(start_x, current_x)
                y2 = max(start_y, current_y)
                
                if x2 - x1 < 10:
                    x2 = x1 + 10
                if y2 - y1 < 10:
                    y2 = y1 + 10
                    
                self.temp_shape.bbox = (x1, y1, x2, y2)
                self.pdf_view.queue_draw()
            return
        
        if (getattr(self, 'table_drag_state', None) is not None or self.dragged_object) \
                and not self._drag_past_threshold(offset_x, offset_y):
            return

        if getattr(self, 'table_drag_state', None) is not None:
            state = gesture.get_current_event_state() if hasattr(gesture, 'get_current_event_state') else 0
            try:
                keep_ratio = bool(state & Gdk.ModifierType.SHIFT_MASK)
            except TypeError:
                keep_ratio = False
            self._update_table_drag(offset_x, offset_y, keep_ratio)
            return

        if not self.dragged_object:
            return

        if self.resize_handle:
            if self.resize_handle == "rotate":
                self._handle_rotate_update(gesture, offset_x, offset_y)
            else:
                self._handle_resize_update(offset_x, offset_y)
            return
        if self.tool_mode not in ("select", "drag"):
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return

        # Finish formatting before changing geometry so moving text creates one
        # history entry rather than being recorded as a formatting change too.
        self.commit_pending_format_change()

        delta_x, delta_y = self._visual_to_unrotated_delta(offset_x / self.zoom_level, offset_y / self.zoom_level)

        start_obj_x, start_obj_y = self.drag_object_start_pos
        new_x = start_obj_x + delta_x
        new_y = start_obj_y + delta_y

        start_bbox = self.drag_begin_state['bbox']
        w = start_bbox[2] - start_bbox[0]
        h = start_bbox[3] - start_bbox[1]
        snapped = self._snap_object_rect(fitz.Rect(new_x, new_y, new_x + w, new_y + h), move=True)
        delta_x += snapped.x0 - new_x
        delta_y += snapped.y0 - new_y
        new_x, new_y = snapped.x0, snapped.y0
        
        self.dragged_object.x = new_x
        self.dragged_object.y = new_y
        self.dragged_object.bbox = (new_x, new_y, new_x + w, new_y + h)
        
        if isinstance(self.dragged_object, EditableText):
            self.dragged_object.baseline = self.drag_begin_state['baseline'] + delta_y

            self.selected_text = self.dragged_object
            self.selected_image = None
            self.selected_shape = None
            self.selected_stroke = None
        
        elif isinstance(self.dragged_object, EditableImage):
            self.selected_image = self.dragged_object
            self.selected_text = None
            self.selected_shape = None
            self.selected_stroke = None
            
        elif isinstance(self.dragged_object, EditableShape):
            self.selected_shape = self.dragged_object
            self.selected_image = None
            self.selected_text = None
            self.selected_stroke = None

        elif isinstance(self.dragged_object, EditableStroke):
            start_points = self.drag_begin_state.get('points', [])
            self.dragged_object.points = [(p[0] + delta_x, p[1] + delta_y) for p in start_points]
            self.dragged_object.recalculate_bbox()
            self.selected_stroke = self.dragged_object
            self.selected_shape = None
            self.selected_image = None
            self.selected_text = None

        self.pdf_view.queue_draw()

    def _drag_past_threshold(self, offset_x, offset_y):
        """A click with a slight hand movement must not move, resize, rotate or snap the object."""
        if not getattr(self, '_drag_moved', False):
            if math.hypot(offset_x, offset_y) < DRAG_THRESHOLD:
                return False
            self._drag_moved = True
        return True

    def _handle_rotate_update(self, gesture, offset_x, offset_y):
        """Handle dynamic rotation update while dragging the stalk rotation handle."""
        if not self.dragged_object or not hasattr(self, 'rotate_center') or not hasattr(self, 'rotate_pointer_start_angle'):
            return

        current_x = self.drag_start_pos[0] + offset_x
        current_y = self.drag_start_pos[1] + offset_y
        cx, cy = self.rotate_center

        cur_dx = current_x - cx
        cur_dy = current_y - cy

        if math.hypot(cur_dx, cur_dy) < 2.0:
            return

        cur_pointer_angle = math.degrees(math.atan2(cur_dy, cur_dx))
        angle_delta = cur_pointer_angle - self.rotate_pointer_start_angle
        new_rot = (self.rotate_start_angle + angle_delta) % 360.0

        # Check Shift key modifier for 15-degree increment snapping
        shift_pressed = False
        try:
            state = gesture.get_current_event_state()
            shift_pressed = bool(state & Gdk.ModifierType.SHIFT_MASK)
        except Exception:
            pass

        if shift_pressed:
            new_rot = round(new_rot / 15.0) * 15.0 % 360.0
        else:
            new_rot = round(new_rot, 1) % 360.0

        if hasattr(self.dragged_object, 'set_rotation'):
            self.dragged_object.set_rotation(new_rot)
        else:
            self.dragged_object.rotation = new_rot

        if hasattr(self, 'status_label') and self.status_label:
            self.status_label.set_text(_("status_object_rotation", f"{new_rot:.1f}°"))

        if hasattr(self, '_update_rotation_controls'):
            self._update_rotation_controls(self.dragged_object)

        self.pdf_view.queue_draw()

    def _snap_object_rect(self, rect, move=False, edges=()):
        """Line a dragged object up with other objects, form fields and the page centre."""
        self._object_guides = []
        from .form_builder import style, snap_rect
        if not self.doc or not style()['snap']:
            return rect
        page = self.doc[self.current_page_index]
        dragged = self.dragged_object
        if page.rotation or getattr(dragged, 'rotation', 0):
            return rect
        table_id = getattr(dragged, 'table_id', None)
        others = [obj.bbox for obj in (*self.editable_texts, *self.editable_shapes, *self.editable_images,
                                        *self.editable_strokes)
                  if obj is not dragged and obj.page_number == self.current_page_index
                  and not (table_id and getattr(obj, 'table_id', None) == table_id)]
        from .document_features import list_form_fields
        others += [field['rect'] for field in list_form_fields(self.doc, [self.current_page_index])]
        snapped, self._object_guides = snap_rect(rect, others, 5 / self.zoom_level, edges=edges, move=move,
                                                 page=page.rect)
        return snapped

    def _handle_resize_update(self, offset_x, offset_y):
        """Handle resize update."""
        if not self.resize_handle or not self.resize_start_bbox or not self.dragged_object:
            return

        x1, y1, x2, y2 = self.resize_start_bbox
        delta_x, delta_y = self._visual_to_unrotated_delta(offset_x / self.zoom_level, offset_y / self.zoom_level)

        if isinstance(self.dragged_object,EditableText):
            original=self.drag_begin_state
            width,height=x2-x1,y2-y1
            if width<=0 or height<=0:
                return
            rotation=original.get('rotation',0)
            delta_x,delta_y=pdf_handler.rotate_point(delta_x,delta_y,0,0,-rotation)
            sx=-1 if 'w' in self.resize_handle else 1
            sy=-1 if 'n' in self.resize_handle else 1
            scale=1+(sx*delta_x*width+sy*delta_y*height)/(width*width+height*height)
            scale=max(scale,10/width,10/height,3/original['font_size'])
            nx=x2-width*scale if sx<0 else x1
            ny=y2-height*scale if sy<0 else y1
            anchor_x=x2 if sx<0 else x1
            anchor_y=y2 if sy<0 else y1
            old_anchor=pdf_handler.rotate_point(anchor_x,anchor_y,(x1+x2)/2,(y1+y2)/2,rotation)
            new_anchor=pdf_handler.rotate_point(anchor_x,anchor_y,nx+width*scale/2,ny+height*scale/2,rotation)
            nx+=old_anchor[0]-new_anchor[0]
            ny+=old_anchor[1]-new_anchor[1]
            obj=self.dragged_object
            obj.bbox=(nx,ny,nx+width*scale,ny+height*scale)
            obj.x,obj.y=nx,ny
            obj.font_size=original['font_size']*scale
            obj.baseline=ny+(original['baseline']-y1)*scale
            self.pdf_view.queue_draw()
            return

        new_x1, new_y1, new_x2, new_y2 = x1, y1, x2, y2

        if "w" in self.resize_handle:  # Left handles
            new_x1 = x1 + delta_x
        if "e" in self.resize_handle:  # Right handles
            new_x2 = x2 + delta_x
        if "n" in self.resize_handle:  # Top handles
            new_y1 = y1 + delta_y
        if "s" in self.resize_handle:  # Bottom handles
            new_y2 = y2 + delta_y

        edges = [edge for letter, edge in (('w', 'x0'), ('e', 'x1'), ('n', 'y0'), ('s', 'y1'))
                 if letter in self.resize_handle]
        snapped = self._snap_object_rect(fitz.Rect(new_x1, new_y1, new_x2, new_y2), edges=edges)
        new_x1, new_y1, new_x2, new_y2 = snapped.x0, snapped.y0, snapped.x1, snapped.y1
        min_size = 10
        if new_x2 - new_x1 < min_size:
            if "e" in self.resize_handle:
                new_x2 = new_x1 + min_size
            else:
                new_x1 = new_x2 - min_size
        if new_y2 - new_y1 < min_size:
            if "s" in self.resize_handle:
                new_y2 = new_y1 + min_size
            else:
                new_y1 = new_y2 - min_size

        if isinstance(self.dragged_object, EditableStroke):
            start_points = self.drag_begin_state.get('points', self.dragged_object.points)
            self.dragged_object.scale_to_bbox((new_x1, new_y1, new_x2, new_y2), self.resize_start_bbox, start_points)
        else:
            self.dragged_object.bbox = (new_x1, new_y1, new_x2, new_y2)
            self.dragged_object.x = new_x1
            self.dragged_object.y = new_y1

        self.pdf_view.queue_draw()

    def on_drag_end(self, gesture, offset_x, offset_y):
        """Finalize canvas drag interaction, committing created or modified objects to undo history."""
        if getattr(self,'_form_handle_drag',False):
            self._form_handle_drag=False
            self.form_tools.interaction.end(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        if getattr(self,'_form_drag_active',False):
            self._form_drag_active=False
            return
        if self.tool_mode=='measure' and hasattr(self,'measure_tool'):
            self.measure_tool.end_drag(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        if self.tool_mode=='nodes' and getattr(self,'node_tool',None):
            self.node_tool.end(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        if self.tool_mode=='certificate_signature':
            placement=getattr(self,'_certificate_placement',None)
            if placement:placement.end(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        if getattr(self, '_pan_start', None) is not None:
            self.on_drag_update(gesture, offset_x, offset_y)
            self._pan_start = None
            self._update_cursor_for_tool()
            if hasattr(self, 'continuous_view') and self.continuous_view.enabled:
                self.continuous_view.scrolled(self.pdf_scroll.get_vadjustment())
            return
        if hasattr(self,'stamp_interaction') and self.stamp_interaction.drag:
            self.stamp_interaction.end(offset_x/self.zoom_level,offset_y/self.zoom_level)
            return
        moved = abs(offset_x) > 2 or abs(offset_y) > 2
        if getattr(self, '_selection_box', None):
            self._finish_selection_box(moved)
            return
        if getattr(self, '_erase_drag', None):
            (sx, sy), (ex, ey) = self._erase_drag
            self._erase_drag = None
            if moved:
                # A small margin lets a straight sweep along a line act like a brush.
                rect = fitz.Rect(sx, sy, ex, ey).normalize() + (-1.5, -1.5, 1.5, 1.5)
                self._erase_highlights([rect * self.doc[self.current_page_index].derotation_matrix])
            else:
                self._delete_highlight_at(sx, sy)
            self.pdf_view.queue_draw()
            return
        if self.view_mode and not self.dragging_to_create:
            if self.view_drag_active and moved:
                self.on_drag_update(gesture,offset_x,offset_y)
            self.view_drag_active=False
            self._update_ui_state()
            self.pdf_view.queue_draw()
            return

        if self.tool_mode in ('form_create','form_reposition') and getattr(self.form_tools,'drag_start',None):
            self.form_tools.end_drag(offset_x/self.zoom_level,offset_y/self.zoom_level)
            self.form_tools.drag_start=None
            return

        if self.dragging_to_create:
            self.dragging_to_create = False
            if getattr(self, 'temp_stroke', None) is not None:
                stroke_to_add = self.temp_stroke
                self.temp_stroke = None
                if getattr(stroke_to_add, 'tool_type', None) == 'line':
                    (ax, ay), (bx, by) = stroke_to_add.points[0], stroke_to_add.points[-1]
                    if math.hypot(bx - ax, by - ay) < 3:
                        stroke_to_add.points = []
                if stroke_to_add.points:
                    stroke_to_add.recalculate_bbox()
                    stroke_to_add.original_bbox = stroke_to_add.bbox
                    self.selected_stroke = stroke_to_add
                    self.selected_text = None
                    self.selected_image = None
                    self.selected_shape = None

                    command = AddObjectCommand(self, stroke_to_add)
                    command.execute()
                    self.undo_manager.add_command(command)
                    self.document_modified = True
                    self._refresh_thumbnail(self.current_page_index)
                self.pdf_view.queue_draw()
                self._update_ui_state()
                return

            if self.temp_shape:
                x1, y1, x2, y2 = self.temp_shape.bbox
                if (x2 - x1) < 10 or (y2 - y1) < 10:
                    if self.temp_shape.shape_type in (EditableShape.SHAPE_CHECKMARK, EditableShape.SHAPE_CROSS):
                        cx, cy = self.drag_start_page_pos
                        size = 24.0
                        self.temp_shape.bbox = (cx - size / 2.0, cy - size / 2.0, cx + size / 2.0, cy + size / 2.0)
                        self.temp_shape.x = self.temp_shape.bbox[0]
                        self.temp_shape.y = self.temp_shape.bbox[1]
                    else:
                        self.temp_shape = None
                        self.pdf_view.queue_draw()
                        return
                
                self.shape_tools.apply_defaults(self.temp_shape)
                self.temp_shape.original_bbox = self.temp_shape.bbox
                self.selected_shape = self.temp_shape
                self.selected_text = None
                self.selected_image = None
                self.selected_stroke = None
                
                command = AddObjectCommand(self, self.temp_shape)
                command.execute()
                self.undo_manager.add_command(command)
                self.document_modified = True
                
                self.temp_shape.is_baked = True
                self.temp_shape = None
                self._refresh_thumbnail(self.current_page_index)
                
                self.pdf_view.queue_draw()
                self._update_ui_state()
            elif self.temp_image_bbox:
                x1, y1, x2, y2 = self.temp_image_bbox
                if (x2 - x1) < 20 or (y2 - y1) < 20:
                    self.temp_image_bbox = None
                    self.pdf_view.queue_draw()
                    return
                
                filter_img = Gtk.FileFilter(name=_("image_filter_label"))
                for mime in ["image/png", "image/jpeg", "image/gif", "image/bmp"]:
                    filter_img.add_mime_type(mime)

                def on_image_selected(file):
                    if file:
                        try:
                            with open(file.get_path(), 'rb') as f:
                                image_bytes = f.read()

                            image_obj = EditableImage(
                                bbox=self.temp_image_bbox,
                                page_number=self.current_page_index,
                                xref=None,
                                image_bytes=image_bytes,
                                is_new=True
                            )

                            self.selected_image = image_obj
                            self.selected_text = None
                            self.selected_shape = None
                            command = AddObjectCommand(self, image_obj)
                            command.execute()
                            self.undo_manager.add_command(command)
                            self.document_modified = True
                            self.pdf_view.queue_draw()
                            self._update_ui_state()
                        except Exception as e:
                            show_error_dialog(self, _("err_adding_image_dialog", e), _("err_title"))

                    self.temp_image_bbox = None
                    self.pdf_view.queue_draw()

                show_open_file_dialog(
                    self,
                    _("image_select_title"),
                    filters=[filter_img],
                    callback=on_image_selected
                )
            return
        
        if getattr(self, 'table_drag_state', None) is not None:
            self._clear_table_preview()
            table = self.table_drag_table
            old_states = self.table_drag_state
            new_states = [copy.deepcopy(obj.__dict__) for obj in table.objects]
            self.table_drag_state = None
            self.table_drag_table = None
            self.table_resize_handle = None
            if any(old['bbox'] != new['bbox'] for old, new in zip(old_states, new_states)):
                self._commit_group_edit(table, old_states, new_states)
            self.pdf_view.queue_draw()
            return

        if not self.dragged_object or not hasattr(self, 'drag_begin_state'):
            if self.dragged_object:
                self.dragged_object = None
            self.resize_handle = None
            self.resize_start_bbox = None
            if hasattr(self, 'rotate_center'):
                del self.rotate_center
            if hasattr(self, 'rotate_start_angle'):
                del self.rotate_start_angle
            if hasattr(self, 'rotate_pointer_start_angle'):
                del self.rotate_pointer_start_angle
            self.pdf_view.queue_draw()
            return

        self.commit_pending_format_change()

        old_properties = self.drag_begin_state
        
        new_properties = copy.deepcopy(self.dragged_object.__dict__)

        dragged_obj_ref = self.dragged_object
        self.dragged_object = None
        self.resize_handle = None
        self.resize_start_bbox = None
        del self.drag_begin_state
        if hasattr(self, 'rotate_center'):
            del self.rotate_center
        if hasattr(self, 'rotate_start_angle'):
            del self.rotate_start_angle
        if hasattr(self, 'rotate_pointer_start_angle'):
            del self.rotate_pointer_start_angle
        
        rot_changed = (old_properties.get('rotation', 0.0) != new_properties.get('rotation', 0.0))
        if not getattr(self, '_drag_moved', False) or (
                old_properties.get('bbox') == new_properties.get('bbox') and not rot_changed):
            self.pdf_view.queue_draw()
            return

        if rot_changed:
            old_rot = old_properties.get('rotation', 0.0)
            new_rot = new_properties.get('rotation', 0.0)
            dragged_obj_ref.set_rotation(old_rot)
            command = RotateObjectCommand(self, dragged_obj_ref, old_rot, new_rot)
            command.execute()
            self.undo_manager.add_command(command)
        else:
            logger.debug(_("dbg_creating_drag_command"))
            command = EditObjectCommand(self, dragged_obj_ref, old_properties, new_properties)
            command.execute()
            self.undo_manager.add_command(command)

        if isinstance(dragged_obj_ref, EditableText):
            self.selected_text = dragged_obj_ref
            self.selected_image = None
            self.selected_shape = None
            self.selected_stroke = None
            self.pending_format_change_obj = self.selected_text
            self.before_format_change_state = copy.deepcopy(self.selected_text.__dict__)
            self._update_text_format_controls(self.selected_text)
        elif isinstance(dragged_obj_ref, EditableImage):
            self.selected_image = dragged_obj_ref
            self.selected_text = None
            self.selected_shape = None
            self.selected_stroke = None
        elif isinstance(dragged_obj_ref, EditableShape):
            self.selected_shape = dragged_obj_ref
            self.selected_text = None
            self.selected_image = None
            self.selected_stroke = None
        elif isinstance(dragged_obj_ref, EditableStroke):
            self.selected_stroke = dragged_obj_ref
            self.selected_shape = None
            self.selected_text = None
            self.selected_image = None

        self._update_ui_state()
        self.pdf_view.queue_draw()
