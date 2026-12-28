"""Opening, saving, recent files, recovery, and dropped files."""
from typing import Optional
from .i18n import _, get_setting, set_setting
import os
import threading
from gi.repository import Gtk, Gio, GLib, Gdk
from . import constants, desktop, navigation, paths, preferences
from . import pdf_handler
from .models import DocumentSession
from .ui_components import (
    show_error_dialog, show_save_changes_dialog, show_save_file_dialog,
    show_new_document_dialog
)
from . import session_memory
import logging
try:
    import pymupdf as fitz
except ImportError:
    import fitz

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.gif', '.bmp')


class FilesMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _record_recent_file(self, filepath):
        """Prepend filepath to recent_opened_files setting, deduplicate, and limit to 15."""
        if not filepath:
            return
        path = os.path.abspath(str(filepath))
        recents = [p for p in self.recent_files() if os.path.abspath(p) != path]
        set_setting("recent_opened_files", [path] + recents[:14])
        desktop.add_to_desktop_recents(self, path)
        self._recent_files_changed()

    def recent_files(self):
        """Paths of recently opened files, newest first."""
        recents = get_setting("recent_opened_files", [])
        return [p for p in recents if isinstance(p, str) and p] if isinstance(recents, list) else []

    def _store_open_tabs(self):
        """Remember the open files for the next start; protected ones would ask for a password."""
        if not self.remembers_tabs:
            return
        files = [s.pdf_path for s in self.sessions if s.doc is not None and s.pdf_path and not s.doc.needs_pass]
        active = self._active_session.pdf_path if self._active_session else None
        set_setting('open_tabs', {'files': files, 'active': active if active in files else None})

    def _open_tabs_changed(self):
        if not self._closing:
            self._store_open_tabs()

    def restore_tabs(self):
        """Reopen the files of the last session, skipping those that are gone."""
        stored = get_setting('open_tabs', {})
        files = stored.get('files') if isinstance(stored, dict) else None
        files = [p for p in files if isinstance(p, str) and os.path.isfile(p)] if isinstance(files, list) else []
        # Written again as each file opens, so one that crashes the reader is not retried forever.
        set_setting('open_tabs', {})
        if not files:
            return
        self.open_paths(files)
        active = self.get_session_by_path(stored.get('active')) if stored.get('active') in files else None
        if active is not None:
            self.set_active_session(active)

    def forget_recent_file(self, filepath):
        path = os.path.abspath(filepath)
        set_setting("recent_opened_files", [p for p in self.recent_files() if os.path.abspath(p) != path])
        session_memory.forget_thumbnails([path])
        self._recent_files_changed()

    def clear_recent_files(self):
        """Forget the recent files with their page previews and reading positions."""
        set_setting("recent_opened_files", [])
        session_memory.forget_thumbnails()
        session_memory.forget_positions()
        self._recent_files_changed()

    def _recent_files_changed(self):
        self.welcome_view.refresh_recent_files()
        self.recent_menu.remove_all()
        for path in [p for p in self.recent_files() if os.path.isfile(p)][:10]:
            # Menu labels treat a single underscore as a keyboard mnemonic.
            item = Gio.MenuItem.new(os.path.basename(path).replace('_', '__'), None)
            item.set_action_and_target_value('win.open_recent', GLib.Variant.new_string(path))
            self.recent_menu.append_item(item)
        if not self.recent_menu.get_n_items():
            self.recent_menu.append(_("recent_menu_empty"), 'win.no_recent_files')  # no such action: shown disabled

    def load_document(self, filepath, target_page=None, in_new_tab=None):
        """Load document into active session or a new tab.

        Without a ``target_page``, reading continues where it stopped last time.
        """
        existing_session = self.get_session_by_path(filepath)
        if existing_session:
            self.set_active_session(existing_session)
            if target_page and self.doc:
                self._load_page(target_page)
            return

        active = self._active_session
        if in_new_tab is None:
            in_new_tab = active is not None and active.doc is not None
        # A tab that is still reading another file cannot be reused for this one.
        in_new_tab = in_new_tab or bool(active is not None and active.loading)

        if in_new_tab:
            target_sess = self.create_session(filepath=filepath)
            target_sess.loading = True
            self.add_session(target_sess, switch_to=True)
        else:
            if self.check_unsaved_changes():
                return
            self.close_document()
            if self._active_session is None:
                self._active_session = self.create_session(filepath=filepath)
                self.sessions = [self._active_session]
            target_sess = self._active_session
            target_sess.loading = True
            target_sess.pdf_path = filepath
            target_sess.original_file_path = filepath
            if hasattr(self, 'tab_view') and self.tab_view:
                if getattr(target_sess, 'tab_page', None) is None:
                    self._create_tab_for_session(target_sess)
            self._update_tab_title(target_sess)

        self._show_loading_state(target_sess)

        def _load_async():
            doc, error_msg = pdf_handler.load_pdf_document(filepath)
            GLib.idle_add(self._finish_loading, doc, error_msg, filepath, target_page, target_sess)

        thread = threading.Thread(target=_load_async)
        thread.daemon = True
        thread.start()

    def _show_loading_state(self, session):
        """Name the file being opened; show a spinner when reading it takes a moment."""
        text = _("loading").format(session.title)
        self.status_label.set_text(text)
        self.loading_label.set_text(text)

        def show_spinner():
            if session.loading and self._active_session is session:
                self.loading_label.set_text(text)
                self.stack.set_visible_child_name("loading")
            return GLib.SOURCE_REMOVE
        GLib.timeout_add(250, show_spinner)

    def _finish_loading(self, doc, error_msg, filepath, target_page=None, target_session=None):
        """Finalize document loading, set active session state, and start thumbnail generation."""
        sess = target_session or getattr(self, '_active_session', None)
        if sess is None or sess not in self.sessions:
            # The tab was closed while its file was still being read.
            if doc is not None:
                doc.close()
            return
        if error_msg in ("password_required", "incorrect_password"):
            self._prompt_pdf_password(filepath, target_page, sess, error_msg == "incorrect_password")
            return
        sess.loading = False
        if error_msg:
            show_error_dialog(self, error_msg, _("doc_load_failed"))
            if len(self.sessions) > 1:
                self.remove_session(sess)
            else:
                self.close_document()
                self._update_tab_title(sess)
            self.status_label.set_text(_("doc_load_failed"))
            return
        if not doc:
            return

        options = preferences.opening_options()
        remembered = session_memory.recall_position(filepath) if options['resume'] else None
        if not isinstance(remembered, dict):
            remembered = {}
        if target_page is None:
            page = remembered.get('page', 0)
            target_page = page if isinstance(page, int) and 0 <= page < doc.page_count else 0
        target_page = max(0, min(target_page, doc.page_count - 1))

        sess.doc = doc
        sess.disk_stamp = getattr(doc, 'editor_source_stamp', None)
        sess.can_edit = getattr(doc, 'editor_can_edit', True)
        sess.can_copy = getattr(doc, 'editor_can_copy', True)
        sess.can_print = getattr(doc, 'editor_can_print', True)
        sess.view_mode = not (options['edit'] and sess.can_edit)
        sess.is_repaired_file = getattr(doc, 'is_repaired', False)
        sess.pdf_path = filepath
        sess.original_file_path = filepath
        sess.allow_incremental_save = True
        sess.is_modified = False
        sess.current_page_index = target_page
        layout = remembered.get('mode')
        sess.scroll_mode = layout if layout in preferences.LAYOUT_CHOICES else options['layout']
        self._restore_zoom(sess, options, remembered)
        self._update_tab_title(sess)
        session_memory.store_thumbnail(doc, filepath)
        self._record_recent_file(filepath)
        self._open_tabs_changed()

        if sess.is_repaired_file:
            from .dialogs import toast
            toast(self, _("repaired_notice"), timeout=0, button_label=_("repaired_save_copy"),
                  callback=lambda: (self.set_active_session(sess), self.on_save_as(None, None)))

        if self._active_session is sess:
            self._show_editor()
            self._load_page(target_page)
            if sess.fit_to_view:
                self._schedule_fit_document(sess)
            if self.stack.get_mapped():
                self.pdf_view.grab_focus()
        GLib.idle_add(self._load_thumbnails, sess)
        self._update_ui_state()

    @staticmethod
    def _restore_zoom(session, options, remembered):
        """Zoom from last time when it was stored, else the one chosen in Preferences."""
        fit, zoom = remembered.get('fit'), remembered.get('zoom')
        if fit is None:  # never opened, or remembered by 0.5.0, which always fitted the width
            fit = '' if options['zoom'] == 'actual' else options['zoom']
            zoom = 1.0
        session.fit_to_view = session.fit_on_load = fit in navigation.FIT_MODES
        if session.fit_to_view:
            session.fit_mode = fit
        elif isinstance(zoom, (int, float)):
            session.zoom_level = max(0.1, min(8.0, zoom))

    def _show_editor(self):
        """Leave the start screen."""
        self._at_home = False
        self.stack.set_visible_child_name("editor")
        self.tab_bar.set_visible(True)

    def _prompt_pdf_password(self, filepath, target_page, session, incorrect=False):
        from .window_dialogs import _prompt_pdf_password as dialog
        return dialog(self, filepath, target_page, session, incorrect)

    def close_document(self):
        """Close document."""
        if getattr(self,'_document_only_view',False):
            self._exit_document_view()
        self._cancel_table_drag()
        if hasattr(self,"stamp_interaction"):
            self.stamp_interaction.cancel()
        if hasattr(self,"form_tools"):
            self.form_tools.cancel_drag()
        self._clear_search()
        self._pending_signature = None
        if hasattr(self, '_active_session') and self._active_session:
            if self._active_session.undo_manager:
                self._active_session.undo_manager.clear()
            self._active_session.is_repaired_file = False
            if self._active_session.doc:
                pdf_handler.release_page_snapshots(self._active_session.doc)
                pdf_handler.close_pdf_document(self._active_session.doc)
            self._active_session.close()
            self._active_session.pdf_path = None
            self._active_session.original_file_path = None
            self._active_session.current_page_index = 0
            self._active_session.is_modified = False
            self._active_session.loading = False
            self._active_session.disk_stamp = None
            if self._active_session.pages_model:
                self._active_session.pages_model.remove_all()
        self.temp_stroke = None
        self.hide_text_editor()
        self.pdf_view.set_content_width(1)
        self.pdf_view.set_content_height(1)
        self.pdf_view.queue_draw()
        self._update_ui_state()

    def go_to_welcome(self):
        """Show the start screen, or return to the open document. Documents stay open."""
        if self._at_home and any(s.doc is not None for s in self.sessions):
            self._show_editor()
            self._update_ui_state()
            return
        if getattr(self, 'inline_editor_widget', None) is not None:
            self._apply_and_hide_editor(force_apply=True)
        self._at_home = True
        self.welcome_view.refresh_recent_files()
        self.stack.set_visible_child_name("welcome")
        self.tab_bar.set_visible(False)
        self._hide_search()
        self._update_ui_state()

    def save_document(self, save_path, incremental=False):
        """Save the active document; True only when it was written to ``save_path``.

        Large documents are written in the background: the window stays usable, and
        changes made meanwhile keep the document marked as modified.
        """
        session = self._active_session
        doc = self.doc
        if not doc or session.saving:
            return False
        if hasattr(self,'form_tools') and not self.form_tools.save_values():
            return False
        target = os.path.realpath(save_path)
        other = self.get_session_by_path(save_path)
        if (other is not None and other is not session) or any(s.saving == target for s in self.sessions):
            show_error_dialog(self, _("save_open_elsewhere"), _("save_failed_title"))
            return False
        if not self._confirm_changed_on_disk(session, save_path):
            return False
        if not incremental:
            from .features.protect_ui import confirm_signed_save
            choice = confirm_signed_save(self, save_path)
            if choice is None:
                return False
            incremental = choice == 'incremental'
        name = os.path.basename(save_path)
        session.saving = target
        try:
            self.status_label.set_text(_("saving").format(name))
            if self.inline_editor_widget is not None:
                self._apply_and_hide_editor(force_apply=True)
            self.save_button.set_sensitive(False)
            edits = session.edits
            waited = []
            success, error_msg = pdf_handler.save_document(doc, save_path, incremental=incremental,
                                                           on_background=lambda: waited.append(True))
        finally:
            session.saving = ""
            after_save, session.after_save = session.after_save, None

        if session in self.sessions and session.doc is doc:
            if success:
                self._document_saved(session, save_path, unchanged=session.edits == edits, reload=not waited)
            self.status_label.set_text(_("saved").format(name) if success else _("save_failed"))
        if not success:
            self._report_save_failure(session, save_path, error_msg)
        elif after_save:
            GLib.idle_add(lambda: after_save() and False)
        self._update_ui_state()
        return bool(success)

    def _document_saved(self, session, save_path, unchanged, reload):
        """Update the state of a written document; ``reload`` is off when the user may be mid-action."""
        session_memory.store_thumbnail(session.doc, save_path)
        session.pdf_path = save_path
        session.original_file_path = save_path
        session.disk_stamp = paths.file_stamp(save_path)
        active = session is self._active_session
        if unchanged:
            if hasattr(self, 'recovery'):
                self.recovery.discard(session)
            session.is_modified = False
            if active:
                self.document_modified = False
                if reload:
                    self._load_page(self.current_page_index, preserve_scroll=True)
        self._update_tab_title(session)
        self._record_recent_file(save_path)
        self._open_tabs_changed()

    def _close_after_save(self, session, close):
        """Repeat a request to close once the file being written is complete."""
        session.after_save = close
        self.status_label.set_text(_("closing_after_save"))

    def _confirm_changed_on_disk(self, session, save_path):
        """Ask before replacing changes another program made to the open file."""
        if session.disk_stamp is None or session.pdf_path != save_path:
            return True
        current = paths.file_stamp(save_path)
        if current is None or current == session.disk_stamp:
            return True
        from .dialogs import ask
        return ask(self, _("changed_on_disk_title"), _("changed_on_disk_body", os.path.basename(save_path)),
                   [('cancel', _("btn_cancel"), None), ('replace', _("changed_on_disk_overwrite"), 'destructive')],
                   default='cancel') == 'replace'

    def _report_save_failure(self, session, save_path, error):
        from .dialogs import alert

        def answered(response):
            if response == 'elsewhere' and session in self.sessions:
                self.set_active_session(session)
                self.on_save_as(None, None)
        alert(self, _("save_failed_title"), _("save_failed_body", os.path.basename(save_path), error),
              [('close', _("btn_close"), None), ('elsewhere', _("save_failed_elsewhere"), 'suggested')],
              default='elsewhere', close='close',
              callback=answered)

    def _may_discard(self, session, saved=None):
        """Ask about unsaved changes. True when the document can be closed right away.

        An untitled document first needs a file name, which is asked for without
        blocking: this returns False and ``saved`` runs once the file was written.
        Declining to save does not alter the document, so a later Cancel loses nothing.
        """
        if session != self._active_session:
            self.set_active_session(session)
        response = show_save_changes_dialog(self, session.title)
        if response == Gtk.ResponseType.ACCEPT:
            if session.pdf_path:
                # Changes made while a large file was being written still need an answer.
                return self.save_document(session.pdf_path) and not session.is_modified
            self.on_save_as(None, None, on_saved=saved)
            return False
        return response == Gtk.ResponseType.REJECT

    def check_unsaved_changes(self, session: Optional[DocumentSession] = None):
        """Prompt user to save pending modifications. Returns True if cancelled."""
        target_session = session or getattr(self, '_active_session', None)
        if not target_session or not target_session.is_modified:
            return False
        if not self._may_discard(target_session):
            return True
        target_session.is_modified = False
        return False

    @staticmethod
    def _dropped_paths(value):
        """Local paths of dropped files."""
        files = value.get_files() if isinstance(value, Gdk.FileList) else [value]
        return [f.get_path() for f in files if isinstance(f, Gio.File) and f.get_path()]

    def on_drop(self, drop_target, value, x, y):
        """Open dropped files, insert an image into the page, or offer to add a PDF's pages."""
        dropped = self._dropped_paths(value)
        if not dropped:
            return False
        if len(dropped) == 1 and self.features.editable():
            path = dropped[0]
            if path.lower().endswith('.pdf'):
                self._offer_merge_or_open(path)
                return True
            point = self._page_point_at(x, y)
            if point and path.lower().endswith(IMAGE_EXTENSIONS):
                self._insert_image_file(path, *point)
                return True
        GLib.idle_add(self.open_paths, dropped)
        return True

    def _offer_merge_or_open(self, filepath):
        from .window_dialogs import _offer_merge_or_open as dialog
        return dialog(self, filepath)

    def _merge_pdf_at_position(self, source_pdf_path, insert_position):
        """Insert pages from another PDF file into the active document at insert_position."""
        old_count = self.doc.page_count
        result = self._change_pages(
            lambda:pdf_handler.merge_pdf_pages(self.doc,source_pdf_path,insert_position),
            lambda page:page+self.doc.page_count-old_count if page>=insert_position else page)
        success,message = result[:2]

        if success:
            self._clear_search()
            self.document_modified = True
            self.status_label.set_text(message)
            self._load_thumbnails()
            self._load_page(insert_position)
            self._update_ui_state()
        else:
            show_error_dialog(self, message, _("err_merge_title"))

    def on_open_clicked(self, button=None):
        """Choose one or more files; each opens in its own tab."""
        filter_pdf = Gtk.FileFilter(name=_("filter_pdf"))
        filter_pdf.add_pattern("*.pdf")
        filter_pdf.add_mime_type("application/pdf")
        filter_all = Gtk.FileFilter(name=_("filter_all"))
        filter_all.add_pattern("*")
        from .ops.convert import OPENABLE_EXTENSIONS
        filter_supported = Gtk.FileFilter(name=_("filter_supported"))
        filter_supported.add_mime_type("application/pdf")
        for extension in ("pdf",) + OPENABLE_EXTENSIONS:
            filter_supported.add_pattern(f"*.{extension}")
            filter_supported.add_pattern(f"*.{extension.upper()}")

        from .dialogs import choose_files
        choose_files(self, _("open_pdf_title"), [filter_supported, filter_pdf, filter_all], multiple=True,
                     callback=lambda chosen: GLib.idle_add(self.open_paths, chosen))

    def open_paths(self, filepaths, page=None):
        """Open several files, each in its own tab."""
        for filepath in filepaths:
            self.open_path(filepath, page)
        return GLib.SOURCE_REMOVE

    def open_path(self, filepath, page=None):
        """Open a PDF, or convert another supported format into a new unsaved tab."""
        from .ops.convert import is_convertible
        if filepath and not filepath.lower().endswith('.pdf') and is_convertible(filepath):
            from .features.convert_ui import open_converted
            open_converted(self.features, [filepath])
        else:
            self.load_document(filepath, page)
        return False

    def on_save_clicked(self, button):
        """Save active document to current path or prompt Save As if untitled."""
        if not self.doc:
            return
        if self.current_file_path:
            self.commit_pending_format_change()
            self.save_document(self.current_file_path, incremental=False)
        else:
            self.on_save_as(None, None)

    def on_save_as(self, action, param, on_saved=None):
        """Prompt for a new destination; ``on_saved`` runs only after the file was written."""
        self.commit_pending_format_change()
        if not self.doc: return

        suggested = getattr(self._active_session, 'suggested_name', None)
        initial_name = os.path.basename(self.current_file_path or suggested or "edited_document.pdf")
        filter_pdf = Gtk.FileFilter(name=_("filter_pdf"))
        filter_pdf.add_pattern("*.pdf")
        filter_pdf.add_mime_type("application/pdf")

        session = self._active_session

        def on_save_finish(file):
            if not file or session not in self.sessions:
                return
            path = file.get_path()
            if not path:
                show_error_dialog(self, _("err_not_local"), _("save_failed_title"))
                return
            if not path.lower().endswith('.pdf'):
                path += '.pdf'
            # The dialog does not block: another tab may be active by now.
            self.set_active_session(session)
            if self.save_document(path) and on_saved:
                on_saved()

        show_save_file_dialog(
            self,
            _("save_as_title"),
            initial_name=initial_name,
            filters=[filter_pdf],
            default_filter=filter_pdf,
            callback=on_save_finish
        )

    def on_save_page_pdf(self, action=None, param=None):
        """Save the current page to a separate PDF file."""
        if not self.doc:
            return
        self.commit_pending_format_change()
        if self.inline_editor_widget is not None:
            self._apply_and_hide_editor(force_apply=True)
        doc = self.doc
        page_index = self.current_page_index
        source_path = self.current_file_path
        stem = os.path.splitext(os.path.basename(source_path or "document.pdf"))[0]
        filter_pdf = Gtk.FileFilter(name=_("filter_pdf"))
        filter_pdf.add_pattern("*.pdf")
        filter_pdf.add_mime_type("application/pdf")

        def on_save_finish(file):
            if not file or doc.is_closed:
                return
            path = file.get_path()
            if not path.lower().endswith('.pdf'):
                path += '.pdf'
            if source_path and os.path.realpath(path) == os.path.realpath(source_path):
                show_error_dialog(self, _("err_save_page_same_file"), _("menu_save_page_pdf"))
                return
            success, error = pdf_handler.save_page_as_pdf(doc, page_index, path)
            if success:
                text = _("status_page_pdf_saved", page_index + 1, os.path.basename(path))
                self.status_label.set_text(text)
                desktop.saved_toast(self, text, path)
            else:
                show_error_dialog(self, error, _("menu_save_page_pdf"))

        show_save_file_dialog(
            self, _("menu_save_page_pdf"),
            initial_name=f"{stem}-page-{page_index + 1}.pdf",
            filters=[filter_pdf], default_filter=filter_pdf,
            callback=on_save_finish,
        )

    def on_new_clicked(self, widget=None):
        """Prompt user for dimensions and initialize a new empty PDF document in a tab."""
        def on_create(width_pt, height_pt, num_pages):
            doc, error_msg = pdf_handler.create_new_pdf(width=width_pt, height=height_pt, num_pages=num_pages)

            if error_msg:
                show_error_dialog(self, error_msg)
                return

            if doc:
                self.open_generated_document(doc)
                self.status_label.set_text(_("status_new_doc_created"))

        show_new_document_dialog(self, on_create)

    def _offer_recovery(self):
        """Offer documents autosaved by a session that ended unexpectedly."""
        entries = session_memory.pending_recoveries()
        if not entries:
            return False
        from .dialogs import alert
        names = '\n'.join(f"• {entry.get('title') or 'Untitled'}" for entry in entries[:8])

        def answer(response):
            if response == 'discard':
                for entry in entries:
                    session_memory.discard_recovery(entry)
            if response != 'recover':
                return
            failed = []
            for entry in entries:
                try:
                    doc = fitz.open(entry['recovery_file'])
                    if not doc.page_count:
                        raise ValueError('no pages')
                except Exception as error:
                    logger.warning('Could not open recovery file: %s', error)
                    failed.append(entry['recovery_file'])
                    continue
                stem = os.path.splitext(entry.get('title') or 'document')[0]
                session = self.open_generated_document(doc, suggested_name=f'{stem} (recovered).pdf')
                session.recovered_from = entry.get('original')
                # Replace the old copy with one owned by this run before deleting it.
                if self.recovery.snapshot(session, wait=True):
                    session_memory.discard_recovery(entry)
            if failed:
                from .dialogs import message
                message(self, _("recovery_title"), _("recovery_failed", '\n'.join(failed)))
        alert(self, _("recovery_title"), _("recovery_body", names),
              [('later', _("recovery_later"), None), ('discard', _("recovery_discard"), 'destructive'),
               ('recover', _("recovery_recover"), 'suggested')], 'recover', 'later', answer)
        return False

    def open_generated_document(self, doc, suggested_name=None):
        """Show an in-memory document (new, converted, or generated) in a new unsaved tab."""
        if self._active_session is not None and self._active_session.doc is not None:
            sess = self.create_session()
            self.add_session(sess, switch_to=True)
        else:
            sess = self._active_session or self.create_session()
            if sess not in self.sessions:
                self.add_session(sess, switch_to=True)

        for attribute in ('editor_can_edit', 'editor_can_fill_forms', 'editor_can_copy', 'editor_can_print'):
            if not hasattr(doc, attribute):
                setattr(doc, attribute, True)
        if not hasattr(doc, 'editor_password'):
            doc.editor_password = ''
        sess.doc = doc
        sess.pdf_path = None
        sess.original_file_path = None
        sess.suggested_name = suggested_name
        sess.current_page_index = 0
        sess.is_modified = True
        sess.fit_on_load = True
        sess.fit_to_view = True

        self.set_active_session(sess)
        self.set_title(f"{constants.APP_NAME} - {sess.display_title}")
        self._update_tab_title(sess)
        if hasattr(self, 'stack') and self.stack:
            self.stack.set_visible_child_name("editor")
        if hasattr(self, 'tab_bar') and self.tab_bar:
            self.tab_bar.set_visible(True)

        self._load_thumbnails(sess)
        self._load_page(0)
        self._update_ui_state()
        return sess
