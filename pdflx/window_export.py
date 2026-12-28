"""Export, printing, signatures, and document-level dialogs."""
from .undo_manager import AddObjectCommand
from .i18n import _
import os
from pathlib import Path
import threading
from gi.repository import Gtk, GLib
from . import desktop
from . import pdf_handler
from . import document_features
from .models import EditableImage
from .ui_components import (
    show_error_dialog, show_save_file_dialog
)
from .signature_dialog import VisibleSignatureDialog, CertificateSignatureDialog
from . import signatures
import logging
try:
    import pymupdf as fitz
except ImportError:
    import fitz

logger = logging.getLogger(__name__)


class ExportMixin:
    """Part of PdfEditorWindow; see window.py."""

    def on_document_properties(self, action=None, param=None):
        from .window_dialogs import on_document_properties as dialog
        return dialog(self, action, param)

    def on_bookmarks(self, action=None, param=None):
        from .window_dialogs import on_bookmarks as dialog
        return dialog(self, action, param)

    def on_add_signature(self, action=None, param=None):
        if (self.view_mode or not self.doc or not self.doc.page_count
                or not getattr(self._active_session, 'can_edit', True)):
            return
        doc = self.doc

        def chosen(image_bytes):
            if self.doc is not doc:
                raise signatures.SignatureError(_("signature_document_changed"))
            self._apply_and_hide_editor(force_apply=True)
            self.view_mode = False
            self.on_tool_selected(None, "signature")
            self._pending_signature = (doc, image_bytes)
            self.status_label.set_text(_("signature_click_hint"))
            self._update_cursor_for_tool()
        VisibleSignatureDialog(self, chosen).present()

    def _place_visible_signature(self, x, y):
        pending = self._pending_signature
        if not pending or pending[0] is not self.doc:
            show_error_dialog(self, _("signature_document_changed"), _("signature_add"))
            return
        try:
            rect, rotation = signatures.signature_placement(self.doc[self.current_page_index], pending[1], x, y)
            image = EditableImage(bbox=rect, page_number=self.current_page_index,
                                  xref=None, image_bytes=pending[1], is_new=True, rotation=rotation)
            command = AddObjectCommand(self, image)
            command.execute()
            self.undo_manager.add_command(command)
            self.selected_image = image
            self.selected_text = self.selected_shape = self.selected_stroke = None
            self._pending_signature = None
            self.tool_mode = "select"
            self._update_ui_state()
            self._update_cursor_for_tool()
        except Exception as error:
            show_error_dialog(self, str(error), _("signature_add"))

    def on_sign_certificate(self, action=None, param=None, field_name=None):
        if self.view_mode or not self.doc or not self.doc.page_count:
            return
        if not (getattr(self._active_session, 'can_edit', True) and
                getattr(self._active_session, 'can_copy', True)):
            return
        if not signatures.certificate_signing_available():
            show_error_dialog(self, _("signature_dependency"), _("signature_digital"))
            return
        try:
            self._apply_and_hide_editor(force_apply=True)
            self.commit_pending_format_change()
            source = self.current_file_path
            data = signatures.prepare_signing_pdf(self.doc, source, self.document_modified)
            fields = document_features.list_form_fields(self.doc)
            unsigned = list(dict.fromkeys(field['name'] for field in fields
                            if field['type'] == fitz.PDF_WIDGET_TYPE_SIGNATURE and not field['signed']))
            session = self._active_session

            def saved(path):
                if self._active_session is session:
                    self.load_document(path,in_new_tab=True)
                    self.status_label.set_text(_("signature_saved", path))
                from .dialogs import message
                message(self, _("signature_saved", os.path.basename(path)), path)
            dialog=CertificateSignatureDialog(self, data, source, unsigned, bool(self.doc.needs_pass), saved)
            if field_name in unsigned:dialog.field.set_selected(unsigned.index(field_name)+1)
            dialog.present()
        except Exception as error:
            show_error_dialog(self, str(error), _("signature_digital"))

    def on_find_replace(self, action=None, param=None):
        if not self.doc or not self.document_tools.editable():
            return
        from .find_replace import FindReplaceDialog
        initial = self.search_entry.get_text() if self.search_revealer.get_reveal_child() else ''
        FindReplaceDialog(self, initial).present(self)

    def on_form_fields(self, action=None, param=None):
        """Open the forms sidebar; on a page without fields, Add fields is ready for building."""
        if self.doc and self.form_tools.editable():
            self.form_tools.show()
            from .document_features import list_form_fields
            if not list_form_fields(self.doc, [self.current_page_index]):
                self.form_tools.builder.open()

    def _document_export_filter(self, extension, mime):
        file_filter = Gtk.FileFilter(name=f"{extension.upper()} (*.{extension})")
        file_filter.add_pattern(f"*.{extension}")
        file_filter.add_mime_type(mime)
        return file_filter

    def on_export_page_visual(self, image_format):
        if not self.doc:
            return
        doc = self.doc
        page_index = self.current_page_index
        title_key = "menu_export_page_png" if image_format == 'png' else "menu_export_page_svg"
        mime = "image/png" if image_format == 'png' else "image/svg+xml"
        file_filter = self._document_export_filter(image_format, mime)
        stem = os.path.splitext(os.path.basename(self.current_file_path or "document.pdf"))[0]

        def save(file):
            if not file or doc.is_closed:
                return
            path = file.get_path()
            if not path.lower().endswith(f'.{image_format}'):
                path += f'.{image_format}'
            try:
                document_features.export_page_visual(doc, page_index, path, image_format)
                self.status_label.set_text(_("page_visual_exported", page_index + 1, os.path.basename(path)))
            except Exception as error:
                show_error_dialog(self, str(error), _(title_key))

        show_save_file_dialog(self, _(title_key),
                              initial_name=f"{stem}-page-{page_index + 1}.{image_format}",
                              filters=[file_filter], default_filter=file_filter, callback=save)

    def on_export_range(self, action=None, param=None):
        if not self.doc:
            return
        doc = self.doc
        from .dialogs import OperationDialog

        def export(dialog):
            if doc is not self.doc:
                return
            first, last = first_spin.get_value_as_int(), last_spin.get_value_as_int()
            if first > last:
                raise ValueError(_("invalid_page_range"))
            stem = os.path.splitext(os.path.basename(self.current_file_path or "document.pdf"))[0]
            file_filter = self._document_export_filter("pdf", "application/pdf")
            def save(file):
                if file and not doc.is_closed:
                    path = file.get_path()
                    if not path.lower().endswith('.pdf'):
                        path += '.pdf'
                    try:
                        document_features.export_page_range(doc, first - 1, last - 1, path)
                        self.status_label.set_text(_("range_exported", first, last))
                    except Exception as error:
                        show_error_dialog(self, str(error), _("menu_export_range"))
            show_save_file_dialog(self, _("menu_export_range"),
                                  initial_name=f"{stem}-pages-{first}-{last}.pdf",
                                  filters=[file_filter], default_filter=file_filter, callback=save)

        dialog = OperationDialog(self, _("menu_export_range"), _("btn_save"), width=420, on_apply=export)
        group = dialog.group(_("range_pages"))
        first_spin = dialog.spin(group, _("range_from"), 1, 1, doc.page_count)
        last_spin = dialog.spin(group, _("range_to"), doc.page_count, 1, doc.page_count)
        dialog.show()

    def _export_archive(self, title_key, suffix, exporter):
        if not self.doc:
            return
        doc = self.doc
        stem = os.path.splitext(os.path.basename(self.current_file_path or "document.pdf"))[0]
        file_filter = self._document_export_filter("zip", "application/zip")

        def save(file):
            if not file or doc.is_closed:
                return
            path = file.get_path()
            if not path.lower().endswith('.zip'):
                path += '.zip'
            try:
                count = exporter(doc, path)
                self.status_label.set_text(_("items_exported", count) if count else _("no_items_found"))
            except Exception as error:
                show_error_dialog(self, str(error), _(title_key))

        show_save_file_dialog(self, _(title_key), initial_name=f"{stem}-{suffix}.zip",
                              filters=[file_filter], default_filter=file_filter, callback=save)

    def on_extract_images(self, action=None, param=None):
        self._export_archive("menu_extract_images", "images", document_features.export_images_zip)

    def on_extract_tables(self, action=None, param=None):
        self._export_archive("menu_extract_tables", "tables", document_features.export_tables_zip)

    def on_export_as(self, action=None, param=None):
        """Show modern export dialog with format and layout mode options."""
        self.show_export_dialog(initial_format="DOCX")

    def on_export_docx(self, action=None, param=None):
        """Direct export to DOCX: prompt destination directly, using pdf2docx layout analysis."""
        self._prompt_export_destination("DOCX", mode="standard")

    def on_export_txt(self, action=None, param=None):
        """Direct export to TXT: prompt destination directly."""
        self._prompt_export_destination("TXT", mode="standard")

    def show_export_dialog(self, initial_format="DOCX"):
        """Show modern Libadwaita ExportDialog for document export settings."""
        if not self.doc:
            return
        from .export_dialog import ExportDialog
        dialog = ExportDialog(
            parent_window=self,
            initial_format=initial_format,
            initial_mode="standard",
            on_confirm_callback=self._on_export_dialog_confirmed
        )
        dialog.present()

    def _on_export_dialog_confirmed(self, format_name, mode):
        """Handle confirmed format and mode selection from ExportDialog."""
        self._prompt_export_destination(format_name, mode=mode)

    def _prompt_export_destination(self, format_name, mode="standard"):
        """Prompt file save dialog for chosen format and mode, then execute export."""
        if not self.doc:
            return

        base_name = Path(self.current_file_path).stem if self.current_file_path else "document"
        fmt_upper = str(format_name).upper().strip()
        fmt_lower = fmt_upper.lower()

        export_filters = {
            "DOCX": (_("filter_word"), "*.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            "TXT": (_("filter_txt"), "*.txt", "text/plain"),
        }

        filter_list = []
        default_ff = None
        for name, (pattern_name, pattern, mime) in export_filters.items():
            ff = Gtk.FileFilter()
            ff.set_name(f"{name} - {pattern_name}")
            ff.add_pattern(pattern)
            if mime:
                ff.add_mime_type(mime)
            filter_list.append(ff)
            if name == fmt_upper:
                default_ff = ff

        def on_export_finish(file, selected_filter=None):
            if not file:
                return
            path = file.get_path()
            if not path:
                return
            self._execute_export(fmt_upper, path, mode=mode)

        show_save_file_dialog(
            self,
            _("export_as_title"),
            initial_name=f"{base_name}.{fmt_lower}",
            filters=filter_list,
            default_filter=default_ff,
            callback=on_export_finish
        )

    def _execute_export(self, format_name, output_path, mode="standard", on_finish=None):
        """Execute export asynchronously in a background worker thread."""
        if not self.doc:
            if on_finish and callable(on_finish):
                on_finish(False, _("err_no_doc_msg"))
            return

        fmt_upper = str(format_name).upper().strip()
        fmt_lower = fmt_upper.lower()

        if not output_path.lower().endswith(f".{fmt_lower}"):
            output_path = f"{output_path}.{fmt_lower}"

        self.status_label.set_text(_("status_exporting", fmt_upper))

        try:
            pdf_bytes = self.doc.tobytes(garbage=0, clean=False, deflate=True)
        except Exception:
            try:
                pdf_bytes = self.doc.tobytes()
            except Exception:
                pdf_bytes = None

        doc_payload = pdf_bytes if pdf_bytes is not None else self.doc
        src_path = self.current_file_path

        def worker():
            success = False
            error_msg = _("err_unknown_export_format")
            try:
                if fmt_lower == "docx":
                    success, error_msg = pdf_handler.export_pdf_as_docx(
                        doc_payload, src_path, output_path, mode=mode
                    )
                elif fmt_lower == "txt":
                    success, error_msg = pdf_handler.export_pdf_as_text(
                        doc_payload, output_path, mode=mode
                    )
                elif fmt_lower == "pdf":
                    success, error_msg = pdf_handler.save_document(
                        self.doc, output_path, incremental=False
                    )
                else:
                    success, error_msg = False, _("err_unknown_export_format")
            except Exception as e:
                success = False
                error_msg = str(e)

            GLib.idle_add(self._on_export_finished, success, error_msg, fmt_upper, output_path, on_finish)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

    def _on_export_finished(self, success, error_msg, format_name, output_path, on_finish=None):
        """Handle export completion on the main GTK thread."""
        try:
            if success:
                text = _("status_exported", format_name, os.path.basename(output_path))
                self.status_label.set_text(text)
                desktop.saved_toast(self, text, output_path)
                if format_name.lower() == "pdf":
                    self._update_ui_state()
            else:
                self.status_label.set_text(_("status_export_failed"))
                show_error_dialog(self, _("err_export_failed_msg", error_msg or _("status_export_failed")))
        finally:
            if on_finish and callable(on_finish):
                try:
                    on_finish(success, error_msg)
                except Exception:
                    logger.exception("Completion callback failed")
        return False

    def on_print_activated(self, action, param):
        """Open the pdfLX print dialog for the current document."""
        if not self.doc:
            show_error_dialog(self, _("print_no_doc"), _("print_no_doc_title"))
            return
        
        from .print_dialog import show_print_dialog
        show_print_dialog(self, self.doc)
