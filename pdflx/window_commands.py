"""Keyboard shortcuts and context menus on the page."""
import copy
from .undo_manager import EditObjectCommand, DeleteObjectCommand
from .i18n import _
import re
from gi.repository import Gtk, Gdk
from . import pdf_handler
from .models import EditableText, EditableImage, EditableShape, EditableStroke
from .object_group import ObjectGroup
from . import highlight_tools
import logging
try:
    import pymupdf as fitz
except ImportError:
    import fitz

logger = logging.getLogger(__name__)

ZOOM_KEYS = {Gdk.KEY_plus: 1, Gdk.KEY_equal: 1, Gdk.KEY_KP_Add: 1, Gdk.KEY_minus: -1,
             Gdk.KEY_KP_Subtract: -1, Gdk.KEY_0: 0, Gdk.KEY_KP_0: 0}

# Tools that Escape leaves for the Select tool.
ESCAPE_TOOLS = ("add_text", "add_image", "add_rectangle", "add_ellipse", "add_checkmark", "add_cross",
                "add_shape", "add_line", "pen", "highlighter", "signature", "erase_highlight", "sticky_note",
                "drag")


class CommandsMixin:
    """Part of PdfEditorWindow; see window.py."""

    def on_key_pressed(self, controller, keyval, keycode, state):
        """Handle global keyboard shortcuts (undo/redo, delete, zoom, navigation, escape)."""
        if keyval == Gdk.KEY_F9 and self.doc and not getattr(self, '_document_only_view', False):
            self._toggle_sidebar()
            return True
        if keyval==Gdk.KEY_F11:
            self._toggle_fullscreen()
            return True
        if keyval==Gdk.KEY_Escape and (self.is_fullscreen() or getattr(self,'_document_only_view',False)):
            self._exit_document_view()
            return True
        if self.search_revealer.get_reveal_child() and self.search_entry.is_focus():
            if keyval == Gdk.KEY_Escape:
                self._hide_search()
                return True
            return False
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        forms=getattr(self,'form_tools',None)
        editor=getattr(forms,'inline_editor',None)
        interaction=getattr(forms,'interaction',None)
        if ctrl and keyval in (Gdk.KEY_d,Gdk.KEY_D) and not self.view_mode and interaction:
            field=interaction.current()
            if field:
                forms.duplicate_field(field)
                return True
        if editor:
            focus=self.get_focus()
            if focus and (focus is editor.frame or focus.is_ancestor(editor.frame)):
                if ctrl and keyval in (Gdk.KEY_s,Gdk.KEY_S):
                    self.on_save_clicked(None)
                    return True
                return False

        if ctrl and keyval in ZOOM_KEYS:
            pointer = getattr(self, '_last_pointer_pos', None)
            step = ZOOM_KEYS[keyval]
            if step > 0:
                self.on_zoom_in(focal_point=pointer)
            elif step < 0:
                self.on_zoom_out(focal_point=pointer)
            else:
                self._set_zoom(1.0, focal_point=pointer)
            return True
        if self.navigation.handle_key(keyval, state):
            return True

        if self.view_mode:
            if not ctrl and keyval in (Gdk.KEY_s, Gdk.KEY_S, Gdk.KEY_m, Gdk.KEY_M):
                self.on_tool_selected(None, 'drag' if keyval in (Gdk.KEY_m, Gdk.KEY_M) else 'select')
                return True
            if ctrl and keyval in (Gdk.KEY_z,Gdk.KEY_Z,Gdk.KEY_y,Gdk.KEY_Y):
                redo=keyval in (Gdk.KEY_y,Gdk.KEY_Y) or bool(state&Gdk.ModifierType.SHIFT_MASK)
                action=self.lookup_action('redo' if redo else 'undo')
                if action and action.get_enabled():
                    action.activate(None)
                return True
            if not ctrl and keyval in (Gdk.KEY_h,Gdk.KEY_H):
                self.on_highlight_clicked(None)
                return True
            if ctrl and keyval in (Gdk.KEY_a,Gdk.KEY_A):
                from .reader_selection import characters,select
                text,bounds,quads=select(characters(self.doc[self.current_page_index])) if self.doc else ('',None,[])
                self.view_selected_text=text
                self.view_sel_rect=bounds
                self._active_session.view_selection_quads=quads
                self.pdf_view.queue_draw()
                self._update_ui_state()
                return True
            if keyval == Gdk.KEY_Escape:
                if self.tool_mode in ('highlighter', 'drag', 'erase_highlight'):
                    self.on_tool_selected(None,'select')
                self.view_sel_rect = None
                self.view_sel_start = None
                self.view_selected_text = ""
                self.pdf_view.queue_draw()
                self._update_ui_state()
                return True
            if ctrl and keyval in (Gdk.KEY_c, Gdk.KEY_C):
                if self.view_selected_text and getattr(self._active_session, 'can_copy', True):
                    clipboard = self.get_clipboard()
                    clipboard.set(self.view_selected_text)
                return True
            if ctrl and keyval in (Gdk.KEY_n, Gdk.KEY_N):
                self.on_new_clicked(None)
                return True
            if ctrl and keyval in (Gdk.KEY_o, Gdk.KEY_O):
                self.on_open_clicked(None)
                return True
            if ctrl and keyval in (Gdk.KEY_w, Gdk.KEY_W):
                self.on_close_tab()
                return True
            if ctrl and keyval in (Gdk.KEY_Page_Down, Gdk.KEY_Tab):
                self.on_next_tab()
                return True
            if ctrl and keyval in (Gdk.KEY_Page_Up, Gdk.KEY_ISO_Left_Tab):
                self.on_prev_tab()
                return True
            return False

        if (ctrl and keyval in (Gdk.KEY_c, Gdk.KEY_C)
                and getattr(self, 'selected_table', None) and self.inline_editor_widget is None
                and not isinstance(self.selected_table, ObjectGroup)):
            self.copy_table()
            return True

        if keyval == Gdk.KEY_Escape:
            placement=getattr(self,'_certificate_placement',None)
            if placement:
                placement.cancel()
                self.on_tool_selected(None,'select')
                return True
            if self.stamp_interaction.selected:
                self.stamp_interaction.cancel()
                return True
            if self.tool_mode in ("form_create","form_reposition","stamp"):
                self.on_tool_selected(None,"select")
                return True
            if getattr(self, 'selected_table', None):
                self.selected_table = None
                self.pdf_view.queue_draw()
                self._update_ui_state()
                return True
            if self.inline_editor_widget is not None:
                 self.hide_text_editor()
                 if self.selected_text and self.selected_text.is_new:
                      self.selected_text = None
                      self.pdf_view.queue_draw()
                 elif self.selected_text:
                      self.pdf_view.queue_draw()
                 self._update_ui_state()
                 return True
            elif self.selected_text:
                 self.selected_text = None
                 self.pdf_view.queue_draw()
                 self._update_ui_state()
                 return True
            elif getattr(self, 'selected_stroke', None):
                 self.selected_stroke = None
                 self.pdf_view.queue_draw()
                 self._update_ui_state()
                 return True
            elif self.selected_image or self.selected_shape:
                 self.selected_image = None
                 self.selected_shape = None
                 self.pdf_view.queue_draw()
                 self._update_ui_state()
                 return True
            elif self.tool_mode in ESCAPE_TOOLS:
                 self.on_tool_selected(None, "select")
                 return True

        if keyval == Gdk.KEY_F1:
            self.activate_action("quick_guide", None)
            return True

        if ctrl and keyval in (Gdk.KEY_n, Gdk.KEY_N):
            self.on_new_clicked(None)
            return True
        elif ctrl and keyval in (Gdk.KEY_o, Gdk.KEY_O):
            self.on_open_clicked(None)
            return True
        elif ctrl and keyval in (Gdk.KEY_w, Gdk.KEY_W):
            self.on_close_tab()
            return True
        elif ctrl and keyval in (Gdk.KEY_Page_Down, Gdk.KEY_Tab):
            self.on_next_tab()
            return True
        elif ctrl and keyval in (Gdk.KEY_Page_Up, Gdk.KEY_ISO_Left_Tab):
            self.on_prev_tab()
            return True
        elif ctrl and keyval in (Gdk.KEY_s, Gdk.KEY_S):
            self.on_save_clicked(None)
            return True
        elif ctrl and keyval in (Gdk.KEY_v, Gdk.KEY_V) and self.inline_editor_widget is None:
            return self.paste_clipboard()
        elif (ctrl and keyval in (Gdk.KEY_c, Gdk.KEY_C) and self.inline_editor_widget is None
                and self.copy_selection()):
            return True
        elif ctrl and keyval in (Gdk.KEY_bracketright, Gdk.KEY_bracketleft) and not self.view_mode:
            target = self.selected_text or self.selected_image or self.selected_shape or getattr(self, 'selected_stroke', None)
            if target and self.inline_editor_widget is None:
                from .layering import restack
                self.commit_pending_format_change()
                restack(self, target, keyval == Gdk.KEY_bracketright)
                return True
        elif keyval == Gdk.KEY_Delete:
            self.commit_pending_format_change()
            table = getattr(self, 'selected_table', None)
            if table is not None and self.inline_editor_widget is None:
                from .undo_manager import DeleteObjectsCommand
                command = DeleteObjectsCommand(self, table.objects)
                command.execute()
                self.undo_manager.add_command(command)
                self._update_ui_state()
                return True
            obj_to_delete = self.selected_text or self.selected_image or self.selected_shape or getattr(self, 'selected_stroke', None)
            if obj_to_delete and not (self.inline_editor_widget is not None):
                self._handle_delete_with_confirmation(obj_to_delete, "delete_confirm_title")
                return True
        # Arrow key nudge movement (1pt normal / 10pt with Shift) for selected objects
        group = getattr(self, 'selected_table', None)
        if (isinstance(group, ObjectGroup) and self.inline_editor_widget is None and not self.view_mode
                and keyval in (Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Up, Gdk.KEY_Down)):
            step = 10.0 if bool(state & Gdk.ModifierType.SHIFT_MASK) else 1.0
            dx = {Gdk.KEY_Left: -step, Gdk.KEY_Right: step}.get(keyval, 0.0)
            dy = {Gdk.KEY_Up: -step, Gdk.KEY_Down: step}.get(keyval, 0.0)
            old_states = [copy.deepcopy(obj.__dict__) for obj in group.objects]
            x0, y0, x1, y1 = group.bbox
            group.transform(old_states, (x0, y0, x1, y1), (x0 + dx, y0 + dy, x1 + dx, y1 + dy))
            self._commit_group_edit(group, old_states, [copy.deepcopy(obj.__dict__) for obj in group.objects])
            self.pdf_view.queue_draw()
            return True
        if self.inline_editor_widget is None and keyval in (Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Up, Gdk.KEY_Down):
            selected_obj = self.selected_text or self.selected_image or self.selected_shape or getattr(self, 'selected_stroke', None)
            if selected_obj:
                step = 10.0 if bool(state & Gdk.ModifierType.SHIFT_MASK) else 1.0
                dx, dy = 0.0, 0.0
                if keyval == Gdk.KEY_Left:
                    dx = -step
                elif keyval == Gdk.KEY_Right:
                    dx = step
                elif keyval == Gdk.KEY_Up:
                    dy = -step
                elif keyval == Gdk.KEY_Down:
                    dy = step

                old_properties = copy.deepcopy(selected_obj.__dict__)

                if isinstance(selected_obj, EditableText):
                    selected_obj.x += dx
                    selected_obj.y += dy
                    if getattr(selected_obj, 'baseline', None) is not None:
                        selected_obj.baseline += dy
                    if selected_obj.bbox:
                        x1, y1, x2, y2 = selected_obj.bbox
                        selected_obj.bbox = (x1 + dx, y1 + dy, x2 + dx, y2 + dy)
                elif isinstance(selected_obj, EditableStroke):
                    selected_obj.points = [(p[0] + dx, p[1] + dy) for p in selected_obj.points]
                    selected_obj.recalculate_bbox()
                    selected_obj.original_bbox = selected_obj.bbox
                elif isinstance(selected_obj, (EditableShape, EditableImage)):
                    x1, y1, x2, y2 = selected_obj.bbox
                    selected_obj.bbox = (x1 + dx, y1 + dy, x2 + dx, y2 + dy)
                    selected_obj.x = selected_obj.bbox[0]
                    selected_obj.y = selected_obj.bbox[1]

                new_properties = copy.deepcopy(selected_obj.__dict__)
                selected_obj.__dict__.update(old_properties)

                command = EditObjectCommand(self, selected_obj, old_properties, new_properties)
                command.execute()
                self.undo_manager.add_command(command)
                self.document_modified = True
                self._refresh_thumbnail(self.current_page_index)
                self.pdf_view.queue_draw()
                self._update_ui_state()
                return True

        # Single-key tool selection shortcuts (when not editing text)
        if not ctrl and not (state & Gdk.ModifierType.ALT_MASK) and self.inline_editor_widget is None:
            tool_shortcuts = {
                Gdk.KEY_v: "add_checkmark",
                Gdk.KEY_V: "add_checkmark",
                Gdk.KEY_x: "add_cross",
                Gdk.KEY_X: "add_cross",
                Gdk.KEY_p: "pen",
                Gdk.KEY_P: "pen",
                Gdk.KEY_h: "highlighter",
                Gdk.KEY_H: "highlighter",
                Gdk.KEY_s: "select",
                Gdk.KEY_S: "select",
                Gdk.KEY_t: "add_text",
                Gdk.KEY_T: "add_text",
                Gdk.KEY_i: "add_image",
                Gdk.KEY_I: "add_image",
                Gdk.KEY_m: "drag",
                Gdk.KEY_M: "drag",
                Gdk.KEY_c: "add_ellipse",
                Gdk.KEY_C: "add_ellipse",
                Gdk.KEY_r: "add_rectangle",
                Gdk.KEY_R: "add_rectangle",
            }
            if keyval in tool_shortcuts:
                self.on_tool_selected(None, tool_shortcuts[keyval])
                return True

        return False

    def _on_right_click(self, gesture, n_press, x, y):
        """Display context popover menu tailored to clicked text, shape, image, or empty area."""
        if not self.doc:
            return
        if not self.view_mode and not self._active_session.can_edit:
            return
        if self.inline_editor_widget is not None:
            self._commit_inline_edit()
        from .element_menu import ElementMenu
        if ElementMenu(self).open(x,y):
            return
        
        drawing_area_width = self.pdf_view.get_allocated_width()
        drawing_area_height = self.pdf_view.get_allocated_height()
        page_offset_x = max(0, (drawing_area_width - self.current_pdf_page_width) / 2)
        page_offset_y = max(0, (drawing_area_height - self.current_pdf_page_height) / 2)
        click_x_zoomed = x - page_offset_x
        click_y_zoomed = y - page_offset_y
        page_x = click_x_zoomed / self.zoom_level
        page_y = click_y_zoomed / self.zoom_level
        
        modifiers = Gtk.EventController.get_current_event_state(gesture)
        ctrl_pressed = bool(modifiers & Gdk.ModifierType.CONTROL_MASK)

        if self.view_mode:
            if not self.view_sel_rect or not (self.view_sel_rect[0] <= page_x <= self.view_sel_rect[2] and self.view_sel_rect[1] <= page_y <= self.view_sel_rect[3]):
                clicked_word = pdf_handler.get_word_at_pos(self.doc, self.current_page_index, (page_x, page_y))
                if clicked_word:
                    self._active_session.view_selection_quads=[]
                    self.view_sel_rect = clicked_word['bbox']
                    self.view_selected_text = clicked_word['text']
                    self.pdf_view.queue_draw()
                else:
                    point = fitz.Point(page_x, page_y) * self.doc[self.current_page_index].derotation_matrix
                    if not highlight_tools.highlight_at(self.doc, self.current_page_index, point):
                        return
                    self._clear_view_selection()
            
            if ctrl_pressed and self.view_selected_text:
                import webbrowser
                match = re.search(r'https?://[^\s]+', self.view_selected_text)
                if match:
                    webbrowser.open(match.group(0))
                return
                    
            popover_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            popover_box.set_margin_start(6); popover_box.set_margin_end(6)
            popover_box.set_margin_top(6); popover_box.set_margin_bottom(6)
            
            btn_copy = Gtk.Button(label=_("btn_copy_text"))
            btn_copy.set_sensitive(getattr(self._active_session,'can_copy',True))
            btn_copy.connect("clicked", lambda b: self._handle_context_action("copy_view", None, x, y))
            popover_box.append(btn_copy)
            
            def add(label, callback):
                button = Gtk.Button(label=_(label))
                def activate(_button):
                    popover = getattr(self, 'context_popover', None)
                    if popover:
                        popover.popdown()
                    callback()
                button.connect("clicked", activate)
                popover_box.append(button)
                return button
            self._append_highlight_menu(popover_box, add, page_x, page_y)

            popover=getattr(self,'context_popover',None)
            if popover and popover.get_parent() is self.pdf_view:
                popover.popdown()
                focus=self.get_focus()
                if focus and (focus is popover or focus.is_ancestor(popover)):
                    self.set_focus(None)
            else:
                popover=Gtk.Popover(autohide=True,has_arrow=True)
                popover.set_parent(self.pdf_view)
            self.context_popover=popover
            popover.set_child(popover_box)
            rect = Gdk.Rectangle()
            rect.x = int(x)
            rect.y = int(y)
            rect.width = 1
            rect.height = 1
            self.context_popover.set_pointing_to(rect)
            self.context_popover.popup()
            return

        clicked_text = self._find_text_at_pos(page_x, page_y)
        clicked_shape = self._find_shape_at_pos(page_x, page_y)
        clicked_image = self._find_image_at_pos(page_x, page_y)
        
        popover_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        popover_box.set_margin_start(6); popover_box.set_margin_end(6)
        popover_box.set_margin_top(6); popover_box.set_margin_bottom(6)
        
        if clicked_text:
            self.selected_text = clicked_text
            self.selected_shape = None
            self.selected_image = None
            
            btn_copy = Gtk.Button(label=_("btn_copy"))
            def on_copy_clicked(b):
                if getattr(self, 'word_selection_mode', False) and hasattr(self, 'selected_word'):
                    self.get_clipboard().set(self.selected_word)
                else:
                    self.get_clipboard().set(clicked_text.text)
                if hasattr(self, 'context_popover') and self.context_popover:
                    self.context_popover.popdown()
            btn_copy.connect("clicked", on_copy_clicked)
            popover_box.append(btn_copy)
            
            btn_paste = Gtk.Button(label=_("btn_paste"))
            btn_paste.set_sensitive(False)
            popover_box.append(btn_paste)
            popover_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            
            btn_bold = Gtk.Button(label=_("bold_tip"))
            btn_italic = Gtk.Button(label=_("italic_tip"))
            btn_underline = Gtk.Button(label=_("underline_tip"))
            btn_strikethrough = Gtk.Button(label=_("strikethrough_tip"))
            def on_bold_clicked(b):
                self._toggle_text_bold(clicked_text)
            def on_italic_clicked(b):
                self._toggle_text_italic(clicked_text)
            def on_underline_clicked(b):
                self._toggle_text_underline(clicked_text)
            def on_strikethrough_clicked(b):
                self._toggle_text_strikethrough(clicked_text)
            btn_bold.connect("clicked", on_bold_clicked)
            btn_italic.connect("clicked", on_italic_clicked)
            btn_underline.connect("clicked", on_underline_clicked)
            btn_strikethrough.connect("clicked", on_strikethrough_clicked)
            popover_box.append(btn_bold)
            popover_box.append(btn_italic)
            popover_box.append(btn_underline)
            popover_box.append(btn_strikethrough)
            popover_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

            align_popover_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            align_popover_box.add_css_class("linked")
            btn_al_l = Gtk.Button(icon_name="format-justify-left-symbolic")
            btn_al_l.set_tooltip_text(_("align_left_tip"))
            btn_al_l.connect("clicked", lambda b: self._set_text_alignment(clicked_text, "left"))
            align_popover_box.append(btn_al_l)

            btn_al_c = Gtk.Button(icon_name="format-justify-center-symbolic")
            btn_al_c.set_tooltip_text(_("align_center_tip"))
            btn_al_c.connect("clicked", lambda b: self._set_text_alignment(clicked_text, "center"))
            align_popover_box.append(btn_al_c)

            btn_al_r = Gtk.Button(icon_name="format-justify-right-symbolic")
            btn_al_r.set_tooltip_text(_("align_right_tip"))
            btn_al_r.connect("clicked", lambda b: self._set_text_alignment(clicked_text, "right"))
            align_popover_box.append(btn_al_r)

            btn_al_j = Gtk.Button(icon_name="format-justify-fill-symbolic")
            btn_al_j.set_tooltip_text(_("align_justify_tip"))
            btn_al_j.connect("clicked", lambda b: self._set_text_alignment(clicked_text, "justify"))
            align_popover_box.append(btn_al_j)
            popover_box.append(align_popover_box)
            popover_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            
            btn_hl = Gtk.Button(label=_("menu_highlight"))
            btn_hl.connect("clicked", lambda b: self._handle_context_action("highlight_edit", clicked_text, x, y))
            popover_box.append(btn_hl)
            
            btn_rm_hl = Gtk.Button(label=_("menu_remove_highlight"))
            btn_rm_hl.connect("clicked", lambda b: self._handle_context_action("remove_highlight", clicked_text, x, y))
            popover_box.append(btn_rm_hl)
            
            popover_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            btn_edit = Gtk.Button(label=_("menu_edit_text"))
            btn_edit.connect("clicked", lambda b: self._handle_context_action("edit_text", clicked_text, x, y))
            popover_box.append(btn_edit)
            
            btn_del = Gtk.Button(label=_("delete_confirm"))
            btn_del.add_css_class("destructive-action")
            def on_delete_text(b):
                self._handle_delete_with_confirmation(clicked_text, "delete_text_confirm")
            btn_del.connect("clicked", on_delete_text)
            popover_box.append(btn_del)
            
        elif clicked_shape:
            self.selected_shape = clicked_shape
            self.selected_text = None
            self.selected_image = None
            
            btn_del = Gtk.Button(label=_("menu_delete_shape"))
            btn_del.add_css_class("destructive-action")
            def on_delete_shape(b):
                self._handle_delete_with_confirmation(clicked_shape, "delete_shape_confirm")
            btn_del.connect("clicked", on_delete_shape)
            popover_box.append(btn_del)
            
        elif clicked_image:
            self.selected_image = clicked_image
            self.selected_text = None
            self.selected_shape = None
            
            btn_del = Gtk.Button(label=_("menu_delete_image"))
            btn_del.add_css_class("destructive-action")
            def on_delete_image(b):
                self._handle_delete_with_confirmation(clicked_image, "delete_image_confirm")
            btn_del.connect("clicked", on_delete_image)
            popover_box.append(btn_del)
            
        else:
            popover_box_empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            popover_box_empty.set_margin_start(6); popover_box_empty.set_margin_end(6)
            popover_box_empty.set_margin_top(6); popover_box_empty.set_margin_bottom(6)
            
            btn_paste_new = Gtk.Button(label=_("btn_paste_new"))
            btn_paste_new.connect("clicked", lambda b: self._handle_context_action("paste_new_text", (page_x, page_y), x, y))
            popover_box_empty.append(btn_paste_new)
            btn_paste_table = Gtk.Button(label=_("table_paste"))
            btn_paste_table.connect('clicked', lambda b: (self.context_popover.popdown(), self.on_paste_table()))
            popover_box_empty.append(btn_paste_table)
            
            if hasattr(self, 'context_popover') and self.context_popover:
                self.context_popover.popdown()
                
            self.context_popover = Gtk.Popover(autohide=True, has_arrow=True)
            self.context_popover.set_child(popover_box_empty)
            self.context_popover.set_parent(self.pdf_view)
            rect = Gdk.Rectangle()
            rect.x = int(x)
            rect.y = int(y)
            rect.width = 1
            rect.height = 1
            self.context_popover.set_pointing_to(rect)
            self.context_popover.set_position(Gtk.PositionType.RIGHT)
            self.context_popover.popup()
            return
            
        self._update_ui_state()
        self.pdf_view.queue_draw()
        
        self.context_popover = Gtk.Popover(autohide=True, has_arrow=True)
        self.context_popover.set_child(popover_box)
        self.context_popover.set_parent(self.pdf_view)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        self.context_popover.set_pointing_to(rect)
        self.context_popover.set_position(Gtk.PositionType.RIGHT)
        self.context_popover.popup()

    def _handle_context_action(self, action, obj, x, y):
        """Execute actions dispatched from context menu popovers."""
        if hasattr(self, 'context_popover'):
            self.context_popover.popdown()
            
        if action == "edit_text":
            self._show_inline_editor(obj, click_x=x, click_y=y)
        elif action == "delete":
            self.selected_text = obj if type(obj).__name__ == 'EditableText' else None
            self.selected_shape = obj if type(obj).__name__ == 'EditableShape' else None
            if self.selected_text or self.selected_shape:
                obj_to_delete = self.selected_text or self.selected_shape
                command = DeleteObjectCommand(self, obj_to_delete)
                command.execute()
                self.undo_manager.add_command(command)
                self.selected_text = None
                self.selected_shape = None
                self._update_ui_state()
                self.pdf_view.queue_draw()
        elif action == "copy_view":
            if self.view_selected_text and getattr(self._active_session,'can_copy',True):
                self.get_clipboard().set(self.view_selected_text)
        elif action == "highlight_view":
            self.on_highlight_clicked(None)
        elif action == "remove_highlight_view":
            self._erase_highlights(self._highlight_selection_rects())
            self._clear_view_selection()
        elif action == "highlight_edit":
            self.on_highlight_clicked(None)
        elif action == "remove_highlight":
            rects = self._highlight_selection_rects() if obj is self.selected_text else []
            if not rects and obj and getattr(obj, 'bbox', None):
                rects = [fitz.Rect(obj.bbox)]
            self._erase_highlights(rects)
        elif action == "paste_new_text":
            page_x, page_y = obj
            clipboard = self.get_clipboard()
            def _on_paste_finished(cb, task):
                try:
                    text = cb.read_text_finish(task)
                    if text and text.strip():
                        self._create_text_from_paste(page_x, page_y, text)
                except Exception:
                    pass
            clipboard.read_text_async(None, _on_paste_finished)
        elif action == "toggle_bold":
            if self.view_mode:
                self._convert_view_selection_to_editable()
            if self.selected_text:
                self._toggle_text_bold(self.selected_text)
        elif action == "toggle_italic":
            if self.view_mode:
                self._convert_view_selection_to_editable()
            if self.selected_text:
                self._toggle_text_italic(self.selected_text)
        elif action == "toggle_underline":
            if self.view_mode:
                self._convert_view_selection_to_editable()
            if self.selected_text:
                self._toggle_text_underline(self.selected_text)
        elif action == "toggle_strikethrough":
            if self.view_mode:
                self._convert_view_selection_to_editable()
            if self.selected_text:
                self._toggle_text_strikethrough(self.selected_text)
