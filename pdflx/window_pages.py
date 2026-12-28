"""Page loading, thumbnails, page operations, and search."""
from .undo_manager import DocumentMutationCommand
from .i18n import _
import os
from gi.repository import Gtk, GLib, Gdk
from . import pdf_handler
from .models import PdfPage
from .ui_components import (
    show_error_dialog, show_confirm_dialog
)
import logging

logger = logging.getLogger(__name__)


class PagesMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _toggle_search(self, button=None):
        if not self.doc:
            return
        if self.search_revealer.get_reveal_child():
            self._hide_search()
        else:
            self.search_revealer.set_reveal_child(True)
            self.search_entry.grab_focus()

    def _hide_search(self):
        self.search_revealer.set_reveal_child(False)
        self._clear_search()

    def _clear_search(self):
        self._search_generation += 1
        self._search_document = None
        self.search_results = []
        self.search_current_result = -1
        if hasattr(self, 'search_entry'):
            self._search_resetting = True
            self.search_entry.set_text("")
            self._search_resetting = False
            self.search_count_label.set_text("")
            self.search_revealer.set_reveal_child(False)
            self.search_prev_button.set_sensitive(False)
            self.search_next_button.set_sensitive(False)
        if hasattr(self, 'pdf_view'):
            self.pdf_view.queue_draw()

    def _on_search_changed(self, entry):
        if self._search_resetting:
            return
        self._search_generation += 1
        generation = self._search_generation
        query = entry.get_text().strip()
        self.search_results = []
        self.search_current_result = -1
        self._search_document = self.doc
        self.search_prev_button.set_sensitive(False)
        self.search_next_button.set_sensitive(False)
        self.search_count_label.set_text(_("search_scanning") if query else "")
        self.pdf_view.queue_draw()
        if query and self.doc:
            GLib.timeout_add(200, self._start_search, generation, self.doc, query)

    def _start_search(self, generation, doc, query):
        if generation != self._search_generation or doc is not self.doc:
            return GLib.SOURCE_REMOVE
        GLib.idle_add(self._search_next_page, generation, doc, query, 0)
        return GLib.SOURCE_REMOVE

    def _search_next_page(self, generation, doc, query, page_index):
        if generation != self._search_generation or doc is not self.doc:
            return GLib.SOURCE_REMOVE
        options = {key: button.get_active() for key, button in getattr(self, 'search_option_buttons', {}).items()}
        try:
            if any(options.values()):
                from .ops import text as text_ops
                matches = text_ops.search_page(doc[page_index], query, regex=options['regex'],
                                               case_sensitive=options['case'], whole_word=options['word'])
                self.search_results.extend((page_index, quad.rect) for _match, quads in matches for quad in quads)
            else:
                self.search_results.extend((page_index, rect) for rect in pdf_handler.search_page(doc, page_index, query))
        except Exception as error:
            if page_index == 0:
                self.search_count_label.set_text(str(error))
            logger.warning("Search failed on page %d: %s", page_index + 1, error)
        if page_index + 1 < doc.page_count:
            GLib.idle_add(self._search_next_page, generation, doc, query, page_index + 1)
        elif self.search_results:
            self._go_to_search_result(0)
        else:
            self.search_count_label.set_text(_("search_no_results"))
        return GLib.SOURCE_REMOVE

    def _step_search(self, direction):
        if self.search_results:
            self._go_to_search_result((self.search_current_result + direction) % len(self.search_results))

    def _go_to_search_result(self, index):
        if not self.search_results or self._search_document is not self.doc:
            return
        self.search_current_result = index
        page_index, rect = self.search_results[index]
        if page_index != self.current_page_index:
            self._load_page(page_index)
        self.search_count_label.set_text(_("search_count", index + 1, len(self.search_results)))
        self.search_prev_button.set_sensitive(True)
        self.search_next_button.set_sensitive(True)
        self.pdf_view.queue_draw()

        def scroll_to_result():
            if self.doc is not self._search_document or self.current_page_index != page_index:
                return GLib.SOURCE_REMOVE
            page = self.doc.load_page(page_index)
            visual_rect = rect * page.rotation_matrix
            h_adj = self.pdf_scroll.get_hadjustment()
            v_adj = self.pdf_scroll.get_vadjustment()
            h_adj.set_value(visual_rect.x0 * self.zoom_level - h_adj.get_page_size() / 2)
            v_adj.set_value(visual_rect.y0 * self.zoom_level - v_adj.get_page_size() / 2)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(scroll_to_result)

    def _load_thumbnails(self, session=None):
        """Asynchronously generate and populate sidebar thumbnails for each document page."""
        sess = session or self._active_session
        if not sess or not sess.doc:
            return

        target_doc = sess.doc
        target_model = sess.pages_model
        # Page operations restart this; an older run must not append its pages too.
        run = sess._thumbnail_run = getattr(sess, '_thumbnail_run', 0) + 1
        if target_model is not None:
            target_model.remove_all()
        page_count = pdf_handler.get_page_count(target_doc)
        if self._active_session == sess and hasattr(self, 'page_count_badge') and self.page_count_badge:
            self.page_count_badge.set_text(str(page_count))

        thumb_iter = [0]
        def _load_next_thumb():
            if sess.doc != target_doc or sess._thumbnail_run != run:
                return GLib.SOURCE_REMOVE
            if thumb_iter[0] < page_count:
                index = thumb_iter[0]
                thumb = pdf_handler.generate_thumbnail(target_doc, index, target_width=240)

                if thumb and target_model is not None:
                    pdf_page_obj = PdfPage(index=index, thumbnail=thumb)
                    target_model.append(pdf_page_obj)
                thumb_iter[0] += 1
                if self._active_session == sess:
                    if index % 5 == 0 or index == page_count - 1:
                        self.status_label.set_text(_("thumbnail_loaded").format(index + 1, page_count))
                return GLib.SOURCE_CONTINUE 
            else:
                if self._active_session == sess:
                    if sess.pdf_path:
                        self.status_label.set_text(_("loaded").format(os.path.basename(sess.pdf_path)))
                    else:
                        self.status_label.set_text(_("new_doc_loaded"))
                    self._sync_thumbnail_selection()
                    self._update_ui_state()
                return GLib.SOURCE_REMOVE

        GLib.idle_add(_load_next_thumb)


    def _load_page(self, page_index, preserve_scroll=False, reload_objects=True):
        """Extract editable objects, dimensions, and render page at given index."""
        forms=getattr(self,'form_tools',None)
        finish=getattr(forms,'finish_inline',None)
        if finish and not finish():return
        current_v_scroll = 0
        current_h_scroll = 0
        if preserve_scroll:
            v_adj = self.pdf_scroll.get_vadjustment()
            h_adj = self.pdf_scroll.get_hadjustment()
            if v_adj:
                current_v_scroll = v_adj.get_value()
            if h_adj:
                current_h_scroll = h_adj.get_value()

        if not self.doc or not (0 <= page_index < pdf_handler.get_page_count(self.doc)):
            logger.warning(f"Invalid attempt to load page {page_index}.")
            return

        self.commit_pending_format_change()
        if hasattr(self,"document_tools"):
            self.document_tools.close_note_bubble()
        self._cancel_table_drag()
        if hasattr(self,"stamp_interaction"):
            self.stamp_interaction.cancel()
        if hasattr(self,"form_tools"):
            self.form_tools.cancel_drag()

        cache = self._active_session.page_objects
        old_page_idx = self.current_page_index
        if old_page_idx in cache:
            cache[old_page_idx] = (self.editable_texts, self.editable_shapes,
                                   self.editable_images, self.editable_strokes)
        if page_index not in cache:
            from .page_state import load as load_saved_state
            saved = load_saved_state(self.doc, page_index)
            if saved is not None:
                cache[page_index] = saved
        extract_objects = page_index not in cache
        if not extract_objects:
            (self.editable_texts, self.editable_shapes,
             self.editable_images, self.editable_strokes) = cache[page_index]

        self.current_page_index = page_index
        self.view_sel_start=None
        self.view_sel_rect=None
        self.view_selected_text=''
        self.view_drag_active=False
        self._active_session.view_selection_quads=[]
        self.selected_text = None
        self.selected_image = None
        self.selected_shape = None
        self.selected_stroke = None
        self.selected_table = None
        self.table_drag_state = None
        self.table_drag_table = None
        self._selection_box = None
        self.hide_text_editor()

        if extract_objects:
            texts, error = pdf_handler.extract_editable_text(self.doc, page_index)
            if error:
                show_error_dialog(self, _("text_extract_error", page_index + 1, error))
                self.editable_texts = []
            else:
                self.editable_texts = texts
                
            images, error = pdf_handler.extract_editable_images(self.doc, page_index)
            if error:
                show_error_dialog(self, _("image_extract_error").format(page_index + 1, error))
                self.editable_images = []
            else:
                self.editable_images = images

            shapes, shapes_error = pdf_handler.extract_editable_shapes(self.doc, page_index)
            if shapes_error:
                logger.warning(f"Could not extract shapes from page {page_index + 1}: {shapes_error}")
                self.editable_shapes = []
            else:
                self.editable_shapes = shapes

            strokes, strokes_error = pdf_handler.extract_editable_strokes(self.doc, page_index)
            if strokes_error:
                logger.warning(f"Could not extract strokes from page {page_index + 1}: {strokes_error}")
                self.editable_strokes = []
            else:
                self.editable_strokes = strokes

        cache[page_index] = (self.editable_texts, self.editable_shapes,
                             self.editable_images, self.editable_strokes)
        self.doc.editor_page_models = cache

        page = self.doc.load_page(page_index)
        self.current_pdf_page_width = int(page.rect.width * self.zoom_level)
        self.current_pdf_page_height = int(page.rect.height * self.zoom_level)

        logger.debug(f"Setting pdf_view content size: {self.current_pdf_page_width} x {self.current_pdf_page_height}")
        self.pdf_view.set_content_width(self.current_pdf_page_width)
        self.pdf_view.set_content_height(self.current_pdf_page_height)

        self.pdf_view.queue_draw()
        
        if preserve_scroll:
            GLib.idle_add(self.pdf_scroll.get_vadjustment().set_value, current_v_scroll)
            GLib.idle_add(self.pdf_scroll.get_hadjustment().set_value, current_h_scroll)

        self._sync_thumbnail_selection()
        self._update_ui_state()
        
        fallback_font = None
        for text_obj in self.editable_texts:
            if getattr(text_obj, 'font_fallback_used', False):
                fallback_font = text_obj.font_fallback_used
                break
        if fallback_font:
            self.status_label.set_text(_("font_substituted", fallback_font))
        
        if self.doc and extract_objects:
            pdf_handler.save_page_snapshot(self.doc, page_index)

    def _change_pages(self, operation, remap):
        result = []
        def mutate():
            outcome = operation()
            if not outcome[0]:
                raise ValueError(outcome[1])
            result.extend(outcome)
            session = self._active_session
            new_cache = {}
            for old_page,groups in session.page_objects.items():
                new_page = remap(old_page)
                if new_page is not None:
                    for group in groups:
                        for obj in group:
                            obj.page_number = new_page
                    new_cache[new_page] = groups
            current = remap(self.current_page_index)
            self.current_page_index = min(self.doc.page_count-1,current if current is not None else self.current_page_index)
            session.page_objects = new_cache
            self.doc.editor_page_models = new_cache
            groups = new_cache.get(self.current_page_index,([],[],[],[]))
            (self.editable_texts,self.editable_shapes,self.editable_images,self.editable_strokes) = groups
        success = self._mutate_document(mutate)
        return tuple(result) if success else (False,_("err_during_op",'Page operation failed'))

    def _mutate_document(self, mutation, page_num=None, rebase_pages=(), allow_view=False, allow_form=False):
        can_edit=getattr(self._active_session,'can_edit',True)
        can_fill=bool(self.doc and getattr(self.doc,'editor_can_fill_forms',can_edit))
        if not self.doc or (self.view_mode and not allow_view) or not (can_edit or (allow_form and can_fill)):
            return False
        self._apply_and_hide_editor(force_apply=True)
        self.commit_pending_format_change()
        command = DocumentMutationCommand(self, mutation, page_num, rebase_pages)
        command.form_fill_allowed=allow_form
        command.view_mode_allowed=allow_view
        try:
            if command.execute() is False:
                return False
        except Exception:
            # Roll back a partially applied mutation so the document and its
            # page models stay consistent with the undo history.
            if command.before is not None:
                command.before.restore(self)
                command._refresh()
            raise
        self.undo_manager.add_command(command)
        return True

    def on_thumbnail_drop(self, drop_target, value, x, y):
        """Append the pages of PDFs dropped on the page list."""
        dropped = [path for path in self._dropped_paths(value) if path.lower().endswith('.pdf')]
        if not dropped or not self.features.editable():
            return False  # the window opens the files instead
        for path in dropped:
            self._merge_pdf_at_position(path, pdf_handler.get_page_count(self.doc))
        return True

    def on_prev_page(self, button):
        if self.doc and self.current_page_index > 0:
            self._load_page(self.current_page_index - 1)

    def on_next_page(self, button):
        if self.doc and self.current_page_index < pdf_handler.get_page_count(self.doc) - 1:
            self._load_page(self.current_page_index + 1)

    def on_add_page(self, button):
        """Insert a new blank page with matching dimensions after current page."""
        if self.view_mode or not getattr(self._active_session,'can_edit',True):
            return
        if not self.doc:
            show_error_dialog(self, _("err_no_doc_msg"), _("err_no_doc_title"))
            return

        current_page = self.doc.load_page(self.current_page_index)
        page_width = current_page.rect.width
        page_height = current_page.rect.height
        insert_position = self.current_page_index + 1
        success, message = self._change_pages(
            lambda:pdf_handler.insert_blank_page(self.doc,insert_position,page_width,page_height),
            lambda page:page+1 if page>=insert_position else page)

        if success:
            self._clear_search()
            self.document_modified = True
            self.status_label.set_text(message)
            self._load_thumbnails()
            self._load_page(insert_position)
            self._update_ui_state()
        else:
            show_error_dialog(self, message, _("err_add_page_title"))

    def on_duplicate_page(self, button):
        """Duplicate the current page and select the independent copy."""
        if not self.doc or self.view_mode:
            return
        self.commit_pending_format_change()
        if self.inline_editor_widget is not None:
            self._apply_and_hide_editor(force_apply=True)
        insert_position = self.current_page_index + 1
        current_page = self.current_page_index
        success, message = self._change_pages(
            lambda:pdf_handler.duplicate_page(self.doc,current_page),
            lambda page:page+1 if page>=insert_position else page)
        if success:
            self._clear_search()
            self.document_modified = True
            self._load_thumbnails()
            self._load_page(insert_position)
            self.status_label.set_text(message)
            self._update_ui_state()
        else:
            show_error_dialog(self, message, _("err_duplicate_page_title"))

    def on_delete_page(self, button):
        self._delete_page_at_index(self.current_page_index)

    def _delete_page_at_index(self, page_to_delete):
        """Delete the specified page index with confirmation."""
        if self.view_mode or not getattr(self._active_session,'can_edit',True):
            return
        if not self.doc:
            show_error_dialog(self, _("err_no_doc_open_msg"), _("err_no_doc_title"))
            return

        page_count = pdf_handler.get_page_count(self.doc)
        if page_count <= 1:
            show_error_dialog(self, _("err_cannot_delete_last_page"), _("err_cannot_delete_last_page_title"))
            return

        confirmed = show_confirm_dialog(
            self,
            _("delete_page_warn_msg", page_to_delete + 1),
            _("delete_page_warn_title"),
            destructive=True
        )

        if not confirmed:
            self.status_label.set_text(_("delete_page_cancelled"))
            return

        success, message = self._change_pages(
            lambda:pdf_handler.delete_page(self.doc,page_to_delete),
            lambda page:None if page==page_to_delete else page-1 if page>page_to_delete else page)

        if success:
            self._clear_search()
            self.document_modified = True
            self.status_label.set_text(message)
            new_page_count = pdf_handler.get_page_count(self.doc)
            new_page_index = min(page_to_delete, new_page_count - 1)
            self._load_thumbnails()
            self._load_page(new_page_index)
            self._update_ui_state()
        else:
            show_error_dialog(self, message, _("err_delete_page_title"))

    def rotate_current_page(self, angle_delta, page_index=None):
        """Rotate the specified or current page by angle_delta degrees (+90 or -90)."""
        if not self.doc or self.view_mode or not getattr(self._active_session, 'can_edit', True):
            return
        target_idx = self.current_page_index if page_index is None else page_index
        if not (0 <= target_idx < pdf_handler.get_page_count(self.doc)):
            return
        from .undo_manager import RotatePageCommand
        cmd = RotatePageCommand(self, target_idx, angle_delta)
        cmd.execute()
        self.undo_manager.add_command(cmd)
        msg_key = "status_page_rotated_cw" if angle_delta > 0 else "status_page_rotated_ccw"
        self.status_label.set_text(_(msg_key, target_idx + 1))

    def show_thumbnail_context_menu(self, parent_widget, x, y, page_index):
        """Show context menu for a page thumbnail with rotation and deletion options."""
        if not self.doc or self.view_mode or not getattr(self._active_session, 'can_edit', True):
            return

        if hasattr(self, '_thumb_context_popover') and self._thumb_context_popover:
            self._thumb_context_popover.popdown()
            self._thumb_context_popover.unparent()
            self._thumb_context_popover = None

        popover = Gtk.Popover(autohide=True, has_arrow=True)
        popover_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        popover_box.set_margin_start(6)
        popover_box.set_margin_end(6)
        popover_box.set_margin_top(6)
        popover_box.set_margin_bottom(6)

        btn_cw = Gtk.Button(label=_("rotate_cw"))
        btn_cw.add_css_class("flat")
        btn_cw.set_tooltip_text("Ctrl+Shift+R")
        def on_cw(b):
            popover.popdown()
            self.rotate_current_page(90, page_index=page_index)
        btn_cw.connect("clicked", on_cw)
        popover_box.append(btn_cw)

        btn_ccw = Gtk.Button(label=_("rotate_ccw"))
        btn_ccw.add_css_class("flat")
        btn_ccw.set_tooltip_text("Ctrl+Shift+L")
        def on_ccw(b):
            popover.popdown()
            self.rotate_current_page(-90, page_index=page_index)
        btn_ccw.connect("clicked", on_ccw)
        popover_box.append(btn_ccw)

        in_edit = not getattr(self, 'view_mode', False)
        page_count = pdf_handler.get_page_count(self.doc) if self.doc else 0
        if in_edit and page_count > 1:
            popover_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            btn_del = Gtk.Button(label=_("delete_page_title"))
            btn_del.add_css_class("flat")
            btn_del.add_css_class("destructive-action")
            def on_del(b):
                popover.popdown()
                self._delete_page_at_index(page_index)
            btn_del.connect("clicked", on_del)
            popover_box.append(btn_del)

        popover.set_child(popover_box)
        popover.set_parent(parent_widget)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)
        self._thumb_context_popover = popover
        popover.popup()

    def update_page_label(self):
        """Update the page indicator label with current page number and total count."""
        count = pdf_handler.get_page_count(self.doc) if self.doc else 0
        self.page_label.set_text(_("page_info_count").format(self.current_page_index + 1, count) if count > 0 else _("page_info_count").format(0, 0))

    def on_thumbnail_selected(self, selection_model, position, n_items):
         """Navigate to page selected in the thumbnail sidebar."""
         selected_index = selection_model.get_selected()
         if selected_index != Gtk.INVALID_LIST_POSITION and selected_index != self.current_page_index:
              if hasattr(self, '_syncing_thumb') and self._syncing_thumb: return
              self._load_page(selected_index)

    def _sync_thumbnail_selection(self):
         """Update sidebar thumbnail selection without re-triggering navigation."""
         if not self.doc or not self.thumbnail_selection_model: return
         self._syncing_thumb = True
         self.thumbnail_selection_model.set_selected(self.current_page_index)
         self._syncing_thumb = False

    def on_page_reorder(self, from_index, to_index):
         """Move a page in the document when reordered via drag-and-drop in thumbnail list."""
         if getattr(self, 'view_mode', False) or not self.edit_mode:
             return
         if from_index == to_index or from_index < 0 or to_index < 0:
             return
         
         def remap(page):
             if page==from_index:
                 return to_index
             if from_index<to_index and from_index<page<=to_index:
                 return page-1
             if to_index<from_index and to_index<=page<from_index:
                 return page+1
             return page
         success, message = self._change_pages(lambda:pdf_handler.move_page(self.doc,from_index,to_index),remap)
         
         if success:
             self._clear_search()
             self.document_modified = True
             self.status_label.set_text(message)
             self._load_thumbnails()
             self._load_page(to_index)
             self._update_ui_state()
         else:
             show_error_dialog(self, message, _("err_move_page_title"))

    def _refresh_thumbnail(self, page_index):
        """Regenerate and replace the thumbnail pixbuf for a modified page."""
        if not self.doc or not (0 <= page_index < pdf_handler.get_page_count(self.doc)):
            return
        try:
            thumb = pdf_handler.generate_thumbnail(self.doc, page_index, target_width=240)
            if thumb:
                n = self.pages_model.get_n_items()
                for i in range(n):
                    item = self.pages_model.get_item(i)
                    if item and item.index == page_index:
                        from .models import PdfPage
                        new_item = PdfPage(page_index, thumb)
                        self.pages_model.splice(i, 1, [new_item])
                        GLib.idle_add(self._sync_thumbnail_selection)
                        break
        except Exception as e:
            logger.warning(f"Could not refresh thumbnail for page {page_index + 1}: {e}")
