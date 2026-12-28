"""Selecting, inserting, rotating, and deleting page objects."""
import copy
from .undo_manager import EditObjectCommand, AddObjectCommand, AddTableCommand, DeleteObjectCommand, CompositeCommand, RotateObjectCommand
from .i18n import _, get_setting, set_setting
from pathlib import Path
from gi.repository import Gtk, GLib, Gdk, GdkPixbuf, GObject
from . import pdf_handler
from .models import EditableText, EditableImage, EditableShape, EditableStroke
from .ui_components import (
    show_error_dialog, show_open_file_dialog, render_emoji_to_png_bytes
)
from .table_dialog import TableDialog
from .table_creation import create_table_objects, TableSelection
from .object_group import ObjectGroup
import logging

logger = logging.getLogger(__name__)


class ObjectsMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _is_table_preview_member(self, obj):
        table = getattr(self, 'table_drag_table', None)
        return (getattr(self, 'table_drag_state', None) is not None and table is not None
                and not isinstance(table, ObjectGroup)
                and any(obj is member for member in table.objects))

    def _cancel_table_drag(self):
        states=getattr(self,'table_drag_state',None)
        table=getattr(self,'table_drag_table',None)
        if states is not None and table is not None:
            for obj,state in zip(table.objects,states):
                obj.__dict__.update(copy.deepcopy(state))
        self._clear_table_preview()
        self.table_drag_state=None
        self.table_drag_table=None
        self.table_resize_handle=None

    def _clear_table_preview(self):
        preview = getattr(self, '_table_preview_doc', None)
        if preview is not None:
            pdf_handler.release_page_snapshots(preview)
            pdf_handler.invalidate_page_cache(preview)
            preview.close()
        self._table_preview_doc = None

    def _report_command_error(self, message):
        self.status_label.set_text(message)
        self.pdf_view.queue_draw()
        show_error_dialog(self, message, _("err_title"))

    def _select_table(self, table):
        self.selected_table = table
        self.selected_text = self.selected_image = self.selected_shape = self.selected_stroke = None
        self.word_selection_mode = False
        self._update_ui_state()
        self.pdf_view.queue_draw()

    def _group_member_at(self, group, page_x, page_y):
        """Whether a press lands on a member of the current multiple selection."""
        if not isinstance(group, ObjectGroup):
            return False
        obj = self._object_at_pos(page_x, page_y)
        return obj is not None and group.contains(obj)

    def _selected_objects(self):
        """Every selected canvas object, whatever kind of selection holds it."""
        table = getattr(self, 'selected_table', None)
        if table is not None:
            return list(table.objects)
        obj = (self.selected_text or self.selected_image or self.selected_shape
               or getattr(self, 'selected_stroke', None))
        return [obj] if obj is not None else []

    def _set_object_selection(self, objects):
        """Select one object as usual, or several as a group."""
        self.commit_pending_format_change()
        unique = []
        for obj in objects:
            if all(obj is not item for item in unique):
                unique.append(obj)
        self.selected_table = None
        self.selected_text = self.selected_image = self.selected_shape = self.selected_stroke = None
        self.word_selection_mode = False
        if len(unique) > 1:
            self.selected_table = ObjectGroup(unique)
        elif unique:
            obj = unique[0]
            if isinstance(obj, EditableText):
                self.selected_text = obj
                self.pending_format_change_obj = obj
                self.before_format_change_state = copy.deepcopy(obj.__dict__)
                self._update_text_format_controls(obj)
            elif isinstance(obj, EditableImage):
                self.selected_image = obj
            elif isinstance(obj, EditableShape):
                self.selected_shape = obj
            elif isinstance(obj, EditableStroke):
                self.selected_stroke = obj
        self._update_ui_state()
        self.pdf_view.queue_draw()

    def _toggle_object_selection(self, page_x, page_y):
        """Shift/Ctrl+click: add the object under the pointer to the selection, or take it out."""
        obj = self._object_at_pos(page_x, page_y)
        if obj is None:
            return
        if self.inline_editor_widget is not None:
            self._apply_and_hide_editor()
        # A table joins or leaves the selection whole.
        table = self._find_table_at_pos(page_x, page_y)
        picked = table.objects if table else [obj]
        current = self._selected_objects()
        if any(item is obj for item in current):
            current = [item for item in current if all(item is not other for other in picked)]
        else:
            current += picked
        self._set_object_selection(current)

    def _objects_in_rect(self, rect):
        """Objects on the current page lying wholly inside an unrotated page rectangle."""
        found = []
        for collection in (self.editable_images, self.editable_texts, self.editable_shapes,
                           getattr(self, 'editable_strokes', [])):
            for obj in collection:
                box = obj.bbox
                if (obj.page_number == self.current_page_index and box
                        and rect.x0 <= box[0] and box[2] <= rect.x1 and rect.y0 <= box[1] and box[3] <= rect.y1):
                    found.append(obj)
        return found

    def _extends_selection(self, gesture):
        """Shift or Ctrl held while pressing adds to the selection instead of replacing it."""
        try:
            state = gesture.get_current_event_state()
            return bool(state & (Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.CONTROL_MASK))
        except (AttributeError, TypeError):
            return False

    def _handle_add_image_action(self, page_x_unzoomed, page_y_unzoomed):
        """Handle add image action."""
        filter_img = Gtk.FileFilter(name=_("image_filter_label"))
        for mime in ["image/png", "image/jpeg", "image/gif", "image/bmp"]:
            filter_img.add_mime_type(mime)

        def on_open_finish(file):
            if file:
                self._insert_image_file(file.get_path(), page_x_unzoomed, page_y_unzoomed)

        show_open_file_dialog(self, _("image_select_title"), filters=[filter_img], callback=on_open_finish)

    def _insert_image_file(self, image_path, page_x, page_y):
        try:
            data = Path(image_path).read_bytes()
        except (OSError, TypeError) as error:
            show_error_dialog(self, _("image_add_error", error), _("image_error_title"))
            return
        self._insert_image(data, page_x, page_y)

    def _insert_image(self, image_bytes, page_x, page_y):
        """Add an image to the current page with its top left corner at a visual page position."""
        try:
            loader = GdkPixbuf.PixbufLoader()
            loader.write(image_bytes)
            loader.close()
            pixbuf = loader.get_pixbuf()
            width = 150.0
            height = width * pixbuf.get_height() / max(1, pixbuf.get_width())
            x, y = self._visual_to_unrotated_page_coords(page_x, page_y)
            image = EditableImage(bbox=(x, y, x + width, y + height), page_number=self.current_page_index,
                                  xref=None, image_bytes=image_bytes)
            command = AddObjectCommand(self, image)
            command.execute()
            self.undo_manager.add_command(command)
            self._update_ui_state()
            self.pdf_view.queue_draw()
        except Exception as error:
            show_error_dialog(self, _("image_add_error", error), _("image_error_title"))

    # -- clipboard -------------------------------------------------------------
    def _paste_position(self):
        """Visual page position for pasted content: the pointer, else the middle of the visible page."""
        width, height = self.current_pdf_page_width, self.current_pdf_page_height
        left = max(0, (self.pdf_view.get_width() - width) / 2)
        top = max(0, (self.pdf_view.get_height() - height) / 2)
        x0, y0, x1, y1 = self._visible_page_pixels(left, top) or (0, 0, width, height)
        x1, y1 = min(x1, width), min(y1, height)
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        if self._last_pointer_pos:
            pointer_x, pointer_y = self._last_pointer_pos[0] - left, self._last_pointer_pos[1] - top
            if x0 <= pointer_x <= x1 and y0 <= pointer_y <= y1:
                x, y = pointer_x, pointer_y
        return x / self.zoom_level, y / self.zoom_level

    def paste_clipboard(self):
        """Paste text or an image from the clipboard onto the current page."""
        if not self.features.editable():
            return False
        doc, page_index = self.doc, self.current_page_index
        clipboard = self.get_clipboard()
        formats = clipboard.get_formats()

        def insert(finish, add):
            def received(source, result):
                try:
                    content = finish(source, result)
                except GLib.Error as error:
                    logger.warning("Could not read the clipboard: %s", error)
                    content = None
                if not content:
                    self.status_label.set_text(_("paste_nothing"))
                elif self.doc is doc and self.current_page_index == page_index and self.features.editable():
                    add(content)
            return received

        if formats.contain_gtype(GObject.TYPE_STRING):
            def add_text(text):
                self._create_text_from_paste(*self._visual_to_unrotated_page_coords(*self._paste_position()), text)
            clipboard.read_text_async(None, insert(lambda c, r: c.read_text_finish(r), add_text))
        elif formats.contain_gtype(Gdk.Texture):
            def add_image(texture):
                self._insert_image(texture.save_to_png_bytes().get_data(), *self._paste_position())
            clipboard.read_texture_async(None, insert(lambda c, r: c.read_texture_finish(r), add_image))
        else:
            self.status_label.set_text(_("paste_nothing"))
        return True

    def copy_selection(self):
        """Copy the selected text or image; False when nothing suitable is selected."""
        if not getattr(self._active_session, 'can_copy', True):
            return False
        if self.selected_text:
            word = self.selected_word if self.word_selection_mode else None
            self.get_clipboard().set(word or self.selected_text.text)
            return True
        if self.selected_image and self.selected_image.image_bytes:
            try:
                texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(self.selected_image.image_bytes))
            except GLib.Error as error:
                logger.warning("Could not copy the image: %s", error)
                return False
            # As a plain Gdk.Texture: GTK offers no image formats for its subclasses.
            self.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(GObject.Value(Gdk.Texture, texture)))
            return True
        return False

    def _update_shape_format_controls(self, shape_obj):
        """Update shape format controls."""
        try:
            self.shape_fill_button.handler_block_by_func(self.on_shape_format_changed)
            self.shape_stroke_button.handler_block_by_func(self.on_shape_format_changed)
            self.shape_stroke_width_spin.handler_block_by_func(self.on_shape_format_changed)

            if not shape_obj:
                fill_rgba = Gdk.RGBA()
                fill_rgba.parse("white")
                self.shape_fill_button.set_rgba(fill_rgba)

                stroke_rgba = Gdk.RGBA()
                stroke_rgba.parse("black")
                self.shape_stroke_button.set_rgba(stroke_rgba)

                self.shape_stroke_width_spin.set_value(2.0)
            else:
                fill_r, fill_g, fill_b = shape_obj.fill_color
                fill_rgba = Gdk.RGBA()
                fill_rgba.red, fill_rgba.green, fill_rgba.blue = fill_r, fill_g, fill_b
                fill_rgba.alpha = 1.0
                self.shape_fill_button.set_rgba(fill_rgba)

                stroke_r, stroke_g, stroke_b = shape_obj.stroke_color
                stroke_rgba = Gdk.RGBA()
                stroke_rgba.red, stroke_rgba.green, stroke_rgba.blue = stroke_r, stroke_g, stroke_b
                stroke_rgba.alpha = 1.0
                self.shape_stroke_button.set_rgba(stroke_rgba)

                self.shape_stroke_width_spin.set_value(shape_obj.stroke_width)

        finally:
            self.shape_fill_button.handler_unblock_by_func(self.on_shape_format_changed)
            self.shape_stroke_button.handler_unblock_by_func(self.on_shape_format_changed)
            self.shape_stroke_width_spin.handler_unblock_by_func(self.on_shape_format_changed)
        if hasattr(self, 'shape_tools'):
            self.shape_tools.sync_shape(shape_obj)

    def _update_stroke_format_controls(self, stroke_obj):
        """Update stroke format controls."""
        try:
            self.stroke_color_button.handler_block_by_func(self.on_stroke_format_changed)
            self.stroke_width_spin.handler_block_by_func(self.on_stroke_format_changed)

            if not stroke_obj:
                if self.tool_mode == "highlighter":
                    r, g, b = self.highlighter_color
                    w = self.highlighter_width
                else:
                    r, g, b = self.pen_color
                    w = self.pen_width
            else:
                r, g, b = stroke_obj.stroke_color
                w = stroke_obj.stroke_width

            rgba = Gdk.RGBA()
            rgba.red, rgba.green, rgba.blue, rgba.alpha = r, g, b, 1.0
            self.stroke_color_button.set_rgba(rgba)
            self.stroke_width_spin.set_value(w)
        finally:
            self.stroke_color_button.handler_unblock_by_func(self.on_stroke_format_changed)
            self.stroke_width_spin.handler_unblock_by_func(self.on_stroke_format_changed)
        if hasattr(self, 'shape_tools'):
            self.shape_tools.sync_line(stroke_obj)

    def _update_rotation_controls(self, selected_obj):
        """Sync rotation spin button and reset button with selected object's rotation angle."""
        if not hasattr(self, 'rotation_spin'):
            return

        self.rotation_spin.handler_block_by_func(self.on_object_rotation_spin_changed)
        try:
            if selected_obj:
                rot = round(getattr(selected_obj, 'rotation', 0.0)) % 360
                self.rotation_spin.set_value(rot)
                if hasattr(self, 'rotate_obj_reset_button'):
                    self.rotate_obj_reset_button.set_sensitive(rot != 0)
                if hasattr(self, 'rotate_obj_cw_button'):
                    self.rotate_obj_cw_button.set_sensitive(True)
                if hasattr(self, 'rotate_obj_ccw_button'):
                    self.rotate_obj_ccw_button.set_sensitive(True)
            else:
                self.rotation_spin.set_value(0)
                if hasattr(self, 'rotate_obj_reset_button'):
                    self.rotate_obj_reset_button.set_sensitive(False)
                if hasattr(self, 'rotate_obj_cw_button'):
                    self.rotate_obj_cw_button.set_sensitive(False)
                if hasattr(self, 'rotate_obj_ccw_button'):
                    self.rotate_obj_ccw_button.set_sensitive(False)
        finally:
            self.rotation_spin.handler_unblock_by_func(self.on_object_rotation_spin_changed)

    def on_rotate_object_cw_clicked(self, button=None):
        """Rotate the currently selected object 90 degrees clockwise."""
        selected_obj = self.selected_text or self.selected_image or self.selected_shape or getattr(self, 'selected_stroke', None)
        if not selected_obj:
            return

        old_rot = getattr(selected_obj, 'rotation', 0.0) % 360.0
        new_rot = (old_rot + 90.0) % 360.0

        command = RotateObjectCommand(self, selected_obj, old_rot, new_rot)
        command.execute()
        self.undo_manager.add_command(command)
        if isinstance(selected_obj, EditableText):
            self.selected_text = selected_obj
            self.pending_format_change_obj = selected_obj
            self.before_format_change_state = copy.deepcopy(selected_obj.__dict__)
            self._update_text_format_controls(selected_obj)

    def on_rotate_object_ccw_clicked(self, button=None):
        """Rotate the currently selected object 90 degrees counterclockwise."""
        selected_obj = self.selected_text or self.selected_image or self.selected_shape or getattr(self, 'selected_stroke', None)
        if not selected_obj:
            return

        old_rot = getattr(selected_obj, 'rotation', 0.0) % 360.0
        new_rot = (old_rot - 90.0) % 360.0

        command = RotateObjectCommand(self, selected_obj, old_rot, new_rot)
        command.execute()
        self.undo_manager.add_command(command)
        if isinstance(selected_obj, EditableText):
            self.selected_text = selected_obj
            self.pending_format_change_obj = selected_obj
            self.before_format_change_state = copy.deepcopy(selected_obj.__dict__)
            self._update_text_format_controls(selected_obj)

    def on_rotate_object_reset_clicked(self, button=None):
        """Reset rotation of selected object to 0 degrees."""
        selected_obj = self.selected_text or self.selected_image or self.selected_shape or getattr(self, 'selected_stroke', None)
        if not selected_obj:
            return

        old_rot = getattr(selected_obj, 'rotation', 0.0) % 360.0
        if old_rot == 0.0:
            return

        command = RotateObjectCommand(self, selected_obj, old_rot, 0.0)
        command.execute()
        self.undo_manager.add_command(command)
        if isinstance(selected_obj, EditableText):
            self.selected_text = selected_obj
            self.pending_format_change_obj = selected_obj
            self.before_format_change_state = copy.deepcopy(selected_obj.__dict__)
            self._update_text_format_controls(selected_obj)

    def on_object_rotation_spin_changed(self, spin_button):
        """Handle numeric spin button changes for object rotation."""
        selected_obj = self.selected_text or self.selected_image or self.selected_shape or getattr(self, 'selected_stroke', None)
        if not selected_obj:
            return

        old_rot = getattr(selected_obj, 'rotation', 0.0) % 360.0
        new_rot = float(spin_button.get_value()) % 360.0

        if abs(old_rot - new_rot) < 0.1:
            return

        command = RotateObjectCommand(self, selected_obj, old_rot, new_rot)
        command.execute()
        self.undo_manager.add_command(command)
        if isinstance(selected_obj, EditableText):
            self.selected_text = selected_obj
            self.pending_format_change_obj = selected_obj
            self.before_format_change_state = copy.deepcopy(selected_obj.__dict__)
            self._update_text_format_controls(selected_obj)

    def on_add_table(self, action=None, param=None, cells=None):
        if (self.view_mode or not self.doc or not self.doc.page_count
                or not getattr(self._active_session, 'can_edit', True)):
            return
        doc, page_index = self.doc, self.current_page_index

        def insert(cells, **options):
            if self.doc is not doc or self.current_page_index != page_index:
                raise ValueError(_("table_document_changed"))
            objects = create_table_objects(doc[page_index], cells, **options)
            self._apply_and_hide_editor(force_apply=True)
            self.commit_pending_format_change()
            self.view_mode = False
            self.on_tool_selected(None, "select")
            command = AddTableCommand(self, objects)
            command.execute()
            self.undo_manager.add_command(command)
            self._select_table(TableSelection(objects))
            self._update_cursor_for_tool()
        TableDialog(self, insert, cells=cells).present()

    def on_paste_table(self, action=None, param=None):
        if (self.view_mode or not self.doc or not self.doc.page_count
                or not getattr(self._active_session, 'can_edit', True)):
            return
        from .table_data import parse_table
        doc, page_index = self.doc, self.current_page_index
        def received(clipboard, task):
            try:
                cells = parse_table(clipboard.read_text_finish(task) or '')
                if self.doc is not doc or self.current_page_index != page_index:
                    raise ValueError(_("table_document_changed"))
                self.on_add_table(cells=cells)
            except Exception as error:
                show_error_dialog(self, str(error), _("table_paste"))
        self.get_clipboard().read_text_async(None, received)

    def copy_table(self, table=None):
        from .table_data import selection_cells, to_tsv
        table = table or getattr(self, 'selected_table', None)
        if table and self.doc and getattr(self._active_session, 'can_copy', True):
            self.get_clipboard().set(to_tsv(selection_cells(table, self.doc[table.page_number])))

    def on_shape_format_changed(self, widget, *args):
        """Apply shape fill, stroke color, and line width updates to selection or next shape."""
        fill_rgba = self.shape_fill_button.get_rgba()
        fill_color = (fill_rgba.red, fill_rgba.green, fill_rgba.blue)
        stroke_rgba = self.shape_stroke_button.get_rgba()
        stroke_color = (stroke_rgba.red, stroke_rgba.green, stroke_rgba.blue)
        stroke_width = self.shape_stroke_width_spin.get_value()
        is_transparent = self.shape_transparent_toggle.get_active()
        self.next_shape_fill = fill_color
        self.next_shape_stroke = stroke_color
        self.next_shape_stroke_width = stroke_width
        self.next_shape_transparent = is_transparent

        if self.selected_shape:
            old_properties = copy.deepcopy(self.selected_shape.__dict__)
            changed = False
            if self.selected_shape.fill_color != fill_color:
                self.selected_shape.fill_color = fill_color
                changed = True
            if self.selected_shape.stroke_color != stroke_color:
                self.selected_shape.stroke_color = stroke_color
                changed = True
            if self.selected_shape.stroke_width != stroke_width:
                self.selected_shape.stroke_width = stroke_width
                changed = True
            if self.selected_shape.is_transparent != is_transparent:
                self.selected_shape.is_transparent = is_transparent
                changed = True

            if changed:
                new_properties = copy.deepcopy(self.selected_shape.__dict__)
                self.selected_shape.__dict__.update(old_properties)
                
                command = EditObjectCommand(self, self.selected_shape, old_properties, new_properties)
                command.execute()
                self.undo_manager.add_command(command)
                self.pdf_view.queue_draw()
                self._update_ui_state()

    def on_stroke_format_changed(self, widget, *args):
        """Apply stroke color or line width updates to active drawing tool or selected stroke."""
        stroke_rgba = self.stroke_color_button.get_rgba()
        stroke_color = (stroke_rgba.red, stroke_rgba.green, stroke_rgba.blue)
        stroke_width = self.stroke_width_spin.get_value()

        if self.tool_mode == "highlighter" or (self.selected_stroke and self.selected_stroke.tool_type == "highlighter"):
            self.highlighter_color = stroke_color
            self.highlighter_width = stroke_width
            self.highlight_color_rgba = stroke_rgba
            self.highlight_color_button.set_rgba(stroke_rgba)
        else:
            self.pen_color = stroke_color
            self.pen_width = stroke_width

        if self.selected_stroke:
            old_properties = copy.deepcopy(self.selected_stroke.__dict__)
            changed = False
            if self.selected_stroke.stroke_color != stroke_color:
                self.selected_stroke.stroke_color = stroke_color
                changed = True
            if self.selected_stroke.stroke_width != stroke_width:
                self.selected_stroke.stroke_width = stroke_width
                self.selected_stroke.recalculate_bbox()
                changed = True

            if changed:
                new_properties = copy.deepcopy(self.selected_stroke.__dict__)
                self.selected_stroke.__dict__.update(old_properties)

                command = EditObjectCommand(self, self.selected_stroke, old_properties, new_properties)
                command.execute()
                self.undo_manager.add_command(command)
                self.pdf_view.queue_draw()
                self._update_ui_state()

    def insert_symbol_or_emoji(self, symbol, is_emoji=False):
        """Insert symbol into active text block or create full-color emoji stamp on document."""
        if getattr(self, 'inline_editor_widget', None) is not None and getattr(self, 'inline_text_view', None) is not None:
            buf = self.inline_text_view.get_buffer()
            buf.insert_at_cursor(symbol)
            self.inline_text_view.grab_focus()
            return

        if is_emoji and self.doc and self.current_pdf_page_width > 0:
            try:
                png_bytes = render_emoji_to_png_bytes(symbol, size=96)
                page_w_unzoomed = self.current_pdf_page_width / self.zoom_level
                page_h_unzoomed = self.current_pdf_page_height / self.zoom_level
                stamp_size = 32.0
                stamp_x = max(20.0, (page_w_unzoomed - stamp_size) / 2.0)
                stamp_y = max(20.0, (page_h_unzoomed - stamp_size) / 2.0)

                emoji_obj = EditableImage(
                    bbox=(stamp_x, stamp_y, stamp_x + stamp_size, stamp_y + stamp_size),
                    page_number=self.current_page_index,
                    xref=None,
                    image_bytes=png_bytes,
                    is_new=True
                )
                self.selected_image = emoji_obj
                self.selected_text = None
                self.selected_shape = None
                if hasattr(self, 'selected_stroke'):
                    self.selected_stroke = None

                command = AddObjectCommand(self, emoji_obj)
                command.execute()
                self.undo_manager.add_command(command)
                self.document_modified = True
                self._refresh_thumbnail(self.current_page_index)
                self.pdf_view.queue_draw()
                self._update_ui_state()
                self.status_label.set_text(_("emoji_added", symbol))
                return
            except Exception as e:
                logger.warning(f"Creating emoji stamp: {e}")

        display = Gdk.Display.get_default()
        if display:
            clipboard = display.get_clipboard()
            clipboard.set(symbol)

        self.status_label.set_text(_("symbol_copied", symbol))

    def on_stroke_width_scroll(self, controller, dx, dy):
        """Adjust stroke width of selected shape using mouse wheel scroll."""
        if not self.selected_shape:
            return False
        
        dy_abs = abs(dy)
        increment = 0.5 if dy > 0 else -0.5
        
        new_width = max(0.5, self.selected_shape.stroke_width + increment)
        self.selected_shape.stroke_width = round(new_width, 1)
        
        self.pdf_view.queue_draw()
        return True

    def _run_object_commands(self, commands):
        command = CompositeCommand(self, commands)
        command.execute()
        self.undo_manager.add_command(command)
        self.selected_stroke = None
        self.document_modified = True
        self._refresh_thumbnail(self.current_page_index)
        self._update_ui_state()
        self.pdf_view.queue_draw()

    def _handle_delete_with_confirmation(self, obj, confirmation_key):
        """Handle delete with confirmation."""
        from .ui_components import show_confirm_dialog
        
        if isinstance(obj, EditableText):
            confirm_text = _("delete_text_confirm").format(f"{obj.text[:50]}...")
            confirm_title = _("delete_confirm_title")
        elif isinstance(obj, EditableShape):
            confirm_text = _("delete_shape_confirm")
            confirm_title = _("delete_confirm_title")
        elif isinstance(obj, EditableImage):
            confirm_text = _("delete_image_confirm")
            confirm_title = _("delete_confirm_title")
        elif isinstance(obj, EditableStroke):
            confirm_text = _("delete_shape_confirm")
            confirm_title = _("delete_confirm_title")
        else:
            return

        confirm_needed = get_setting("confirm_delete_objects", True)
        confirmed = True
        if confirm_needed:
            confirmed, do_not_ask = show_confirm_dialog(
                self, confirm_text, confirm_title, destructive=True,
                checkbox_label=_("do_not_ask_again")
            )
            if confirmed and do_not_ask:
                set_setting("confirm_delete_objects", False)
                self._update_confirm_delete_menu_state(False)
            
        if confirmed:
            command = DeleteObjectCommand(self, obj)
            command.execute()
            self.undo_manager.add_command(command)
            self.selected_text = None
            self.selected_image = None
            self.selected_shape = None
            self.selected_stroke = None
            self._update_ui_state()
            self.pdf_view.queue_draw()
            self.status_label.set_text(_("object_deleted"))


    def _create_text_from_paste(self, page_x, page_y, text):
        """Create text from paste."""
        if not self.doc or not text or not text.strip():
            return
        
        try:
            font_family = self._last_font_family or "Liberation Sans"
            font_size = self._last_font_size or 11.0
            is_bold = self._last_is_bold or False
            is_italic = self._last_is_italic or False
            is_strikethrough = getattr(self, '_last_is_strikethrough', False)
            alignment = getattr(self, '_last_alignment', 'left')
            color = self._last_color or (0.0, 0.0, 0.0)
            
            new_text = EditableText(
                x=page_x,
                y=page_y,
                text=text.strip(),
                font_size=font_size,
                font_family=font_family,
                color=color,
                is_new=True,
                baseline=page_y + (font_size * 0.85),
                alignment=alignment
            )
            new_text.is_bold = is_bold
            new_text.is_italic = is_italic
            new_text.is_strikethrough = is_strikethrough
            new_text.page_number = self.current_page_index
            
            self.editable_texts.append(new_text)
            command = AddObjectCommand(self, new_text)
            command.execute()
            self.undo_manager.add_command(command)
            
            self.document_modified = True
            self._refresh_thumbnail(self.current_page_index)
            self._update_ui_state()
            self.pdf_view.queue_draw()
            
        except Exception as e:
            logger.warning(f"Creating text from paste: {e}")
