"""Document tabs, and the state of the active document as window attributes."""
from typing import Optional
from .undo_manager import UndoManager
import os
from gi.repository import Gio, GLib, Adw
from . import constants
from .models import DocumentSession
from . import session_memory
import logging

logger = logging.getLogger(__name__)


class TabsMixin:
    """Part of PdfEditorWindow; see window.py."""

    @property
    def active_session(self) -> DocumentSession:
        """Get current active DocumentSession."""
        return self._active_session

    @active_session.setter
    def active_session(self, session: DocumentSession):
        """Set active DocumentSession."""
        self.set_active_session(session)

    def set_active_session(self, session: DocumentSession):
        """Switch the active document session with clean state isolation and tab synchronization."""
        if session is None:
            return

        if getattr(self,'_document_only_view',False) and self._active_session is not session:
            self._exit_document_view()
        if self._active_session is session:
            if session.doc is not None:
                self._show_editor()
            # Ensure editor_container is parented correctly even if session unchanged
            if getattr(session, 'bin_widget', None) and hasattr(self, 'editor_container'):
                if self.editor_container.get_parent() != session.bin_widget:
                    old_parent = self.editor_container.get_parent()
                    if old_parent:
                        old_parent.set_child(None)
                    session.bin_widget.set_child(self.editor_container)
            return

        self._cancel_table_drag()
        self._pan_start = None
        if hasattr(self,"stamp_interaction"):
            self.stamp_interaction.cancel()
        if hasattr(self,"form_tools"):
            self.form_tools.cancel_drag()
        self.selected_table = None

        if self._active_session and self._active_session.doc:
            try:
                self.commit_pending_format_change()
                if self.inline_editor_widget is not None:
                    self._apply_and_hide_editor(force_apply=True)
            except Exception:
                pass

        self._active_session = session
        self._clear_search()
        if session not in self.sessions:
            self.sessions.append(session)

        # Ensure tab exists in TabView
        if hasattr(self, 'tab_view') and self.tab_view:
            if getattr(session, 'tab_page', None) is None:
                self._create_tab_for_session(session)

            self._is_switching_tabs = True
            try:
                if session.tab_page and self.tab_view.get_selected_page() != session.tab_page:
                    self.tab_view.set_selected_page(session.tab_page)
            finally:
                self._is_switching_tabs = False

        # Attach self.editor_container to active session's bin_widget
        if getattr(session, 'bin_widget', None) is not None and hasattr(self, 'editor_container'):
            current_parent = self.editor_container.get_parent()
            if current_parent != session.bin_widget:
                if current_parent:
                    current_parent.set_child(None)
                session.bin_widget.set_child(self.editor_container)

        if hasattr(self, 'thumbnail_selection_model') and self.thumbnail_selection_model is not None:
            if session.pages_model is not None:
                self._syncing_thumb = True
                try:
                    self.thumbnail_selection_model.set_model(session.pages_model)
                finally:
                    self._syncing_thumb = False

        if session.doc is not None:
            self.set_title(f"{constants.APP_NAME} - {session.display_title}")
            self._show_editor()
            if hasattr(self, 'pdf_scroll'):
                has_objects = bool(session.editable_texts or session.editable_shapes or session.editable_strokes or session.editable_images or session.is_modified)
                self._load_page(session.current_page_index, reload_objects=(not has_objects))
                if session.fit_on_load or session.fit_to_view:
                    self._schedule_fit_document(session)
            if hasattr(self, 'thumbnail_selection_model') and self.thumbnail_selection_model:
                try:
                    self.thumbnail_selection_model.set_selected(session.current_page_index)
                except Exception:
                    pass
        elif session.loading:
            self._show_loading_state(session)
        else:
            self.set_title(constants.APP_NAME)
            if hasattr(self, 'stack') and self.stack:
                any_docs = any(s.doc is not None for s in self.sessions)
                if not any_docs:
                    self.stack.set_visible_child_name("welcome")
                    if hasattr(self, 'tab_bar') and self.tab_bar:
                        self.tab_bar.set_visible(False)
                else:
                    self.stack.set_visible_child_name("editor")
                    if hasattr(self, 'tab_bar') and self.tab_bar:
                        self.tab_bar.set_visible(True)

        self._update_tab_title(session)
        self._update_ui_state()
        if hasattr(self, 'pdf_view') and self.pdf_view:
            self.pdf_view.queue_draw()

    def _create_tab_for_session(self, session: DocumentSession):
        """Create and bind an Adw.TabPage in tab_view for the given DocumentSession."""
        if not hasattr(self, 'tab_view') or self.tab_view is None:
            return None
        if getattr(session, 'tab_page', None) is not None:
            return session.tab_page

        bin_widget = Adw.Bin()
        bin_widget.set_vexpand(True)
        bin_widget.set_hexpand(True)
        page = self.tab_view.append(bin_widget)
        session.tab_page = page
        session.bin_widget = bin_widget

        if hasattr(self, 'editor_container') and self.editor_container is not None:
            if session == self._active_session or self.editor_container.get_parent() is None:
                old_parent = self.editor_container.get_parent()
                if old_parent:
                    old_parent.set_child(None)
                bin_widget.set_child(self.editor_container)

        self._update_tab_title(session)
        return page

    def _update_tab_title(self, session: DocumentSession):
        """Sync tab title, tooltip, and dirty indicators for the given session."""
        if not session or not getattr(session, 'tab_page', None):
            return
        try:
            page = session.tab_page
            display_title = session.display_title
            page.set_title(display_title)
            # Tab tooltips are Pango markup; an unescaped "&" would hide the whole tooltip.
            page.set_tooltip(GLib.markup_escape_text(session.pdf_path or session.title))
            page.set_icon(Gio.ThemedIcon.new("x-office-document-symbolic"))
            page.set_loading(session.loading)
        except Exception as error:
            logger.warning("Could not update the tab title: %s", error)

    def get_session_by_tab_page(self, page) -> Optional[DocumentSession]:
        """Find the DocumentSession associated with the specified Adw.TabPage."""
        if not page or not self.sessions:
            return None
        page_child = page.get_child() if hasattr(page, 'get_child') else None
        for s in self.sessions:
            if getattr(s, 'tab_page', None) == page:
                return s
            if page_child is not None and getattr(s, 'bin_widget', None) == page_child:
                return s
        return None

    def _on_tab_selected_page_changed(self, tab_view, pspec):
        """Handle user tab selection changes from Adw.TabBar or keyboard navigation."""
        if getattr(self, '_is_switching_tabs', False):
            return
        if not hasattr(self, 'tab_view') or self.tab_view is None:
            return
        selected_page = self.tab_view.get_selected_page()
        if not selected_page:
            return
        target_session = self.get_session_by_tab_page(selected_page)
        if target_session and target_session != self._active_session:
            self.set_active_session(target_session)

    def _on_tab_close_page(self, tab_view, page) -> bool:
        """Handle tab close request, prompting to save unsaved modifications."""
        session = self.get_session_by_tab_page(page)
        if session and session.saving:
            self._close_after_save(session, lambda: self.tab_view.close_page(page))
            self.tab_view.close_page_finish(page, False)
            return True
        if session and session.is_modified and session.doc is not None:
            if not self._may_discard(session, lambda: self.close_session(session)):
                self.tab_view.close_page_finish(page, False)
                return True
        self.tab_view.close_page_finish(page, True)
        if session:
            session.tab_page = None
            self.remove_session(session)
        return True

    def _on_tab_page_reordered(self, tab_view, page, position):
        """Update internal session list order when user drags and reorders tabs."""
        session = self.get_session_by_tab_page(page)
        if session and session in self.sessions:
            self.sessions.remove(session)
            self.sessions.insert(position, session)

    def _on_tab_extra_drag_drop(self, tab_bar, page, value):
        """Open files dropped onto the tab bar, each in its own tab."""
        paths = self._dropped_paths(value)
        if paths:
            GLib.idle_add(self.open_paths, paths)
        return bool(paths)

    def create_session(self, doc=None, filepath=None) -> DocumentSession:
        """Create a new DocumentSession configured for this window."""
        session = DocumentSession(
            doc=doc,
            pdf_path=filepath,
            original_file_path=filepath,
            undo_manager=UndoManager(self)
        )
        return session

    def add_session(self, session: DocumentSession, switch_to: bool = True):
        """Add a session to the session pool and create a tab for it."""
        if session not in self.sessions:
            self.sessions.append(session)
        if hasattr(self, 'tab_view') and self.tab_view:
            if getattr(session, 'tab_page', None) is None:
                self._create_tab_for_session(session)
        if switch_to:
            self.set_active_session(session)

    def close_session(self, session):
        """Close a tab that needs no further questions."""
        page = session.tab_page
        if page is not None:
            session.is_modified = False
            self.tab_view.close_page(page)

    def remove_session(self, session_or_id):
        """Remove a session from the session pool, close its tab, and cleanly close it."""
        target_session = None
        if isinstance(session_or_id, DocumentSession):
            target_session = session_or_id
        elif isinstance(session_or_id, str):
            target_session = self.get_session_by_id(session_or_id)

        if not target_session or target_session not in self.sessions:
            return

        self.sessions.remove(target_session)

        if hasattr(self, 'editor_container') and self.editor_container.get_parent() == getattr(target_session, 'bin_widget', None):
            if target_session.bin_widget:
                target_session.bin_widget.set_child(None)

        if hasattr(self, 'tab_view') and self.tab_view and getattr(target_session, 'tab_page', None):
            page = target_session.tab_page
            target_session.tab_page = None
            try:
                self.tab_view.close_page(page)
            except Exception:
                pass

        if target_session.doc is not None and target_session.pdf_path:
            session_memory.remember_position(target_session.pdf_path, target_session.current_page_index,
                                             target_session.zoom_level, target_session.scroll_mode,
                                             target_session.fit_mode if target_session.fit_to_view else '')
        if hasattr(self, 'recovery'):
            self.recovery.discard(target_session)
        target_session.close()

        if self._active_session == target_session or self._active_session not in self.sessions:
            selected_page = self.tab_view.get_selected_page() if hasattr(self, 'tab_view') and self.tab_view else None
            candidate = self.get_session_by_tab_page(selected_page) if selected_page else None
            if candidate and candidate != target_session and candidate in self.sessions:
                self.set_active_session(candidate)
            else:
                remaining_with_doc = [s for s in self.sessions if s.doc is not None]
                if remaining_with_doc:
                    self.set_active_session(remaining_with_doc[-1])
                elif self.sessions:
                    self.set_active_session(self.sessions[-1])
                else:
                    new_session = self.create_session()
                    self._active_session = new_session
                    self.sessions = [new_session]
                    if hasattr(self, 'tab_view') and self.tab_view:
                        self._create_tab_for_session(new_session)
                    self.close_document()
                    if hasattr(self, 'stack') and self.stack:
                        self.stack.set_visible_child_name("welcome")
                    if hasattr(self, 'tab_bar') and self.tab_bar:
                        self.tab_bar.set_visible(False)
        self._open_tabs_changed()

    def get_session_by_id(self, session_id: str):
        """Retrieve session by UUID."""
        for s in self.sessions:
            if s.session_id == session_id:
                return s
        return None

    def get_session_by_path(self, filepath: str):
        """Retrieve session by canonical file path."""
        if not filepath:
            return None
        try:
            norm_target = os.path.realpath(filepath)
        except Exception:
            norm_target = filepath
        for s in self.sessions:
            if s.pdf_path:
                try:
                    if os.path.realpath(s.pdf_path) == norm_target:
                        return s
                except Exception:
                    if s.pdf_path == filepath:
                        return s
        return None

    @property
    def doc(self):
        """Active document object."""
        return self._active_session.doc if self._active_session else None

    @doc.setter
    def doc(self, val):
        if self._active_session:
            self._active_session.doc = val

    @property
    def current_file_path(self):
        """Active document file path."""
        return self._active_session.pdf_path if self._active_session else None

    @current_file_path.setter
    def current_file_path(self, val):
        if self._active_session:
            self._active_session.pdf_path = val
            self._update_tab_title(self._active_session)

    @property
    def original_file_path(self):
        """Active document original file path."""
        return self._active_session.original_file_path if self._active_session else None

    @original_file_path.setter
    def original_file_path(self, val):
        if self._active_session:
            self._active_session.original_file_path = val

    @property
    def current_page_index(self):
        """Active document current page index."""
        return self._active_session.current_page_index if self._active_session else 0

    @current_page_index.setter
    def current_page_index(self, val):
        if self._active_session:
            self._active_session.current_page_index = val

    @property
    def zoom_level(self):
        """Active document zoom level."""
        return self._active_session.zoom_level if self._active_session else 1.0

    @zoom_level.setter
    def zoom_level(self, val):
        if self._active_session:
            self._active_session.zoom_level = val

    @property
    def view_mode(self):
        """Active document view mode flag."""
        return self._active_session.view_mode if self._active_session else True

    @view_mode.setter
    def view_mode(self, val):
        if self._active_session:
            self._active_session.view_mode = val

    @property
    def document_modified(self):
        """Active document modified flag."""
        return self._active_session.is_modified if self._active_session else False

    @document_modified.setter
    def document_modified(self, val):
        if self._active_session:
            self._active_session.is_modified = val
            self._active_session.edits += 1
            self._update_tab_title(self._active_session)
            if val and hasattr(self, 'get_title'):
                title = self.get_title()
                if not title.endswith("*"):
                    self.set_title(title + "*")
            elif not val and hasattr(self, 'get_title'):
                title = self.get_title()
                if title.endswith("*"):
                    self.set_title(title[:-1])

    @property
    def allow_incremental_save(self):
        """Active document allow incremental save flag."""
        return self._active_session.allow_incremental_save if self._active_session else True

    @allow_incremental_save.setter
    def allow_incremental_save(self, val):
        if self._active_session:
            self._active_session.allow_incremental_save = val

    @property
    def is_repaired_file(self):
        """Active document repaired file flag."""
        return self._active_session.is_repaired_file if self._active_session else False

    @is_repaired_file.setter
    def is_repaired_file(self, val):
        if self._active_session:
            self._active_session.is_repaired_file = val

    @property
    def undo_manager(self):
        """Active document undo manager."""
        return self._active_session.undo_manager if self._active_session else None

    @undo_manager.setter
    def undo_manager(self, val):
        if self._active_session:
            self._active_session.undo_manager = val

    @property
    def pages_model(self):
        """Active document pages model."""
        return self._active_session.pages_model if self._active_session else None

    @pages_model.setter
    def pages_model(self, val):
        if self._active_session:
            self._active_session.pages_model = val

    @property
    def editable_texts(self):
        """Active document editable texts list."""
        return self._active_session.editable_texts if self._active_session else []

    @editable_texts.setter
    def editable_texts(self, val):
        if self._active_session:
            self._active_session.editable_texts = val

    @property
    def editable_images(self):
        """Active document editable images list."""
        return self._active_session.editable_images if self._active_session else []

    @editable_images.setter
    def editable_images(self, val):
        if self._active_session:
            self._active_session.editable_images = val

    @property
    def editable_shapes(self):
        """Active document editable shapes list."""
        return self._active_session.editable_shapes if self._active_session else []

    @editable_shapes.setter
    def editable_shapes(self, val):
        if self._active_session:
            self._active_session.editable_shapes = val

    @property
    def editable_strokes(self):
        """Active document editable strokes list."""
        return self._active_session.editable_strokes if self._active_session else []

    @editable_strokes.setter
    def editable_strokes(self, val):
        if self._active_session:
            self._active_session.editable_strokes = val

    @property
    def selected_text(self):
        """Active document selected text."""
        return self._active_session.selected_text if self._active_session else None

    @selected_text.setter
    def selected_text(self, val):
        if self._active_session:
            self._active_session.selected_text = val

    @property
    def selected_image(self):
        """Active document selected image."""
        return self._active_session.selected_image if self._active_session else None

    @selected_image.setter
    def selected_image(self, val):
        if self._active_session:
            tools=getattr(self,'image_tools',None)
            if tools and tools.panel and tools.panel.image is not val:
                tools.panel.finish()
            self._active_session.selected_image = val
            if tools: GLib.idle_add(tools.sync)

    @property
    def selected_shape(self):
        """Active document selected shape."""
        return self._active_session.selected_shape if self._active_session else None

    @selected_shape.setter
    def selected_shape(self, val):
        if self._active_session:
            self._active_session.selected_shape = val

    @property
    def selected_stroke(self):
        """Active document selected stroke."""
        return self._active_session.selected_stroke if self._active_session else None

    @selected_stroke.setter
    def selected_stroke(self, val):
        if self._active_session:
            self._active_session.selected_stroke = val

    @property
    def view_sel_start(self):
        """Active document view mode selection start."""
        return self._active_session.view_sel_start if self._active_session else None

    @view_sel_start.setter
    def view_sel_start(self, val):
        if self._active_session:
            self._active_session.view_sel_start = val

    @property
    def view_sel_rect(self):
        """Active document view mode selection rectangle."""
        return self._active_session.view_sel_rect if self._active_session else None

    @view_sel_rect.setter
    def view_sel_rect(self, val):
        if self._active_session:
            self._active_session.view_sel_rect = val

    @property
    def view_selected_text(self):
        """Active document view mode selected text."""
        return self._active_session.view_selected_text if self._active_session else ""

    @view_selected_text.setter
    def view_selected_text(self, val):
        if self._active_session:
            self._active_session.view_selected_text = val

    @property
    def view_drag_active(self):
        """Active document view drag active flag."""
        return self._active_session.view_drag_active if self._active_session else False

    @view_drag_active.setter
    def view_drag_active(self, val):
        if self._active_session:
            self._active_session.view_drag_active = val

    @property
    def selected_word(self):
        """Active document selected word."""
        return self._active_session.selected_word if self._active_session else None

    @selected_word.setter
    def selected_word(self, val):
        if self._active_session:
            self._active_session.selected_word = val

    @property
    def selected_word_start_char(self):
        """Active document selected word start char index."""
        return self._active_session.selected_word_start_char if self._active_session else None

    @selected_word_start_char.setter
    def selected_word_start_char(self, val):
        if self._active_session:
            self._active_session.selected_word_start_char = val

    @property
    def selected_word_end_char(self):
        """Active document selected word end char index."""
        return self._active_session.selected_word_end_char if self._active_session else None

    @selected_word_end_char.setter
    def selected_word_end_char(self, val):
        if self._active_session:
            self._active_session.selected_word_end_char = val

    @property
    def word_selection_mode(self):
        """Active document word selection mode flag."""
        return self._active_session.word_selection_mode if self._active_session else False

    @word_selection_mode.setter
    def word_selection_mode(self, val):
        if self._active_session:
            self._active_session.word_selection_mode = val

    def on_close_tab(self, action=None, param=None):
        """Close the currently active tab or document."""
        if hasattr(self, 'tab_view') and self.tab_view:
            selected_page = self.tab_view.get_selected_page()
            if selected_page:
                self.tab_view.close_page(selected_page)
                return
        if self.check_unsaved_changes():
            return
        self.close_document()

    def on_next_tab(self, action=None, param=None):
        """Switch to next document tab."""
        if hasattr(self, 'tab_view') and self.tab_view and self.tab_view.get_n_pages() > 1:
            self.tab_view.select_next_page()

    def on_prev_tab(self, action=None, param=None):
        """Switch to previous document tab."""
        if hasattr(self, 'tab_view') and self.tab_view and self.tab_view.get_n_pages() > 1:
            self.tab_view.select_previous_page()

    @property
    def edit_mode(self):
        """Return True if currently in edit mode."""
        return not getattr(self, 'view_mode', True)
