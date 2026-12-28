"""Printing: page rendering, the print job runner and the system dialog fallback."""
import io
import logging
import os
import tempfile
import traceback

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import GLib, Gtk
import cairo
try:
    import pymupdf as fitz
except ImportError:
    import fitz
from .i18n import _

logger = logging.getLogger(__name__)

# Highest resolution sent to the printer; enough for text and scans without
# producing huge spool files.
MAX_PRINT_DPI = 300
SCALE_FIT, SCALE_SHRINK, SCALE_ACTUAL = 'fit', 'shrink', 'actual'
SIDES = {Gtk.PrintDuplex.SIMPLEX: 'one-sided', Gtk.PrintDuplex.HORIZONTAL: 'two-sided-long-edge',
         Gtk.PrintDuplex.VERTICAL: 'two-sided-short-edge'}
PRINTER_TIMEOUT = 30  # seconds to wait for a printer that does not answer
_submitting: list = []  # jobs on their way to the print system


def page_surface(page, scale, gray=False):
    """Render ``page`` to a cairo surface at ``scale`` (1.0 = 72 dpi)."""
    colorspace = fitz.csGRAY if gray else fitz.csRGB
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=colorspace, alpha=False)
    return cairo.ImageSurface.create_from_png(io.BytesIO(pix.tobytes('png')))


def placement(page_w, page_h, area_w, area_h, mode=SCALE_FIT):
    """Scale and offset that place a page inside a printable area."""
    fit = min(area_w / page_w, area_h / page_h)
    scale = fit if mode == SCALE_FIT else min(1.0, fit) if mode == SCALE_SHRINK else 1.0
    return scale, (area_w - page_w * scale) / 2, (area_h - page_h * scale) / 2


def is_landscape(page):
    rect = page.rect
    return rect.width > rect.height


def draw_page(cr, page, area_w, area_h, mode=SCALE_FIT, gray=False, dpi=MAX_PRINT_DPI):
    """Paint one PDF page centred in an ``area_w`` × ``area_h`` point area."""
    rect = page.rect
    if rect.width <= 0 or rect.height <= 0:
        return
    scale, dx, dy = placement(rect.width, rect.height, area_w, area_h, mode)
    render = scale * min(dpi, MAX_PRINT_DPI) / 72
    surface = page_surface(page, render, gray)
    cr.save()
    cr.rectangle(0, 0, area_w, area_h)
    cr.clip()
    cr.translate(dx, dy)
    cr.scale(rect.width * scale / surface.get_width(), rect.height * scale / surface.get_height())
    cr.set_source_surface(surface, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_GOOD)
    cr.paint()
    cr.restore()


def run_print(parent_window, doc, job, on_done):
    """Print without the system dialog using the choices in ``job``.

    ``job`` keys: pages (0-based list), printer (Gtk.Printer or None),
    export_path (for Print to File), copies, collate, orientation
    ('auto'|'portrait'|'landscape'), paper (Gtk.PaperSize), scaling, gray,
    duplex (Gtk.PrintDuplex). ``on_done(ok, message)`` is called once: right away
    for a file, and when the print system has taken the job for a printer.
    """
    if not doc or not job['pages']:
        on_done(False, _('print_no_doc'))
        return
    printer, copies = job.get('printer'), job.get('copies', 1)
    settings = Gtk.PrintSettings()
    settings.set_n_copies(copies)
    settings.set_collate(job.get('collate', True))
    settings.set_use_color(not job.get('gray', False))
    duplex = job.get('duplex', Gtk.PrintDuplex.SIMPLEX)
    settings.set_duplex(duplex)
    # GTK only passes options named cups-* on; its own dialog adds this one itself.
    settings.set('cups-sides', SIDES[duplex])
    if printer is not None:
        settings.set_printer(printer.get_name())
    setup = Gtk.PageSetup()
    setup.set_paper_size_and_default_margins(job['paper'])
    if job.get('orientation') == 'landscape':
        setup.set_orientation(Gtk.PageOrientation.LANDSCAPE)

    def finish(ok, message):
        if ok:
            parent_window._print_settings = settings
            parent_window._page_setup = setup
        on_done(ok, message)

    if job.get('export_path') or printer is None or not printer.accepts_pdf():
        finish(*_run_operation(parent_window, doc, job, settings, setup, job.get('export_path')))
        return
    # Lay the pages out in a temporary PDF and hand that to the printer. Asking
    # Gtk.PrintOperation to print without its dialog can wait for the printer forever.
    handle, path = tempfile.mkstemp(prefix='pdflx-print-', suffix='.pdf')
    os.close(handle)

    def sent(ok, message):
        try:
            os.unlink(path)
        except OSError:
            logger.warning('Could not remove %s', path)
        finish(ok, message)

    single = settings.copy()
    single.set_n_copies(1)  # the printer makes the copies
    ok, message = _run_operation(parent_window, doc, job, single, setup, path)
    if not ok:
        sent(ok, message)
        return
    paper = Gtk.PageSetup()  # landscape pages are already landscape in the file
    paper.set_paper_size_and_default_margins(job['paper'])
    _submit(parent_window.get_application(), printer, path, job.get('name') or 'pdfLX', settings, paper, sent)


def _run_operation(parent_window, doc, job, settings, setup, export_path=None):
    """Lay out and draw the pages, into ``export_path`` if given. Returns (ok, message)."""
    pages, orientation = list(job['pages']), job.get('orientation', 'auto')
    operation = Gtk.PrintOperation.new()
    operation.set_print_settings(settings)
    operation.set_default_page_setup(setup)
    operation.set_n_pages(len(pages))
    operation.set_unit(Gtk.Unit.POINTS)
    operation.set_use_full_page(False)
    operation.set_embed_page_setup(True)
    operation.set_job_name(job.get('name') or 'pdfLX')

    def request_setup(_operation, _context, page_nr, page_setup):
        if orientation == 'auto':
            landscape = is_landscape(doc.load_page(pages[page_nr]))
            page_setup.set_orientation(Gtk.PageOrientation.LANDSCAPE if landscape else Gtk.PageOrientation.PORTRAIT)

    def draw(_operation, context, page_nr):
        try:
            draw_page(context.get_cairo_context(), doc.load_page(pages[page_nr]), context.get_width(),
                      context.get_height(), job.get('scaling', SCALE_FIT), job.get('gray', False),
                      context.get_dpi_x() or MAX_PRINT_DPI)
        except Exception:  # one bad page must not abort the whole job
            traceback.print_exc()

    operation.connect('request-page-setup', request_setup)
    operation.connect('draw-page', draw)
    action = Gtk.PrintOperationAction.PRINT
    if export_path:
        operation.set_export_filename(export_path)
        action = Gtk.PrintOperationAction.EXPORT
    try:
        result = operation.run(action, parent_window)
    except Exception as error:
        traceback.print_exc()
        return False, _('print_start_failed').format(error)
    if result == Gtk.PrintOperationResult.ERROR:
        return False, _('print_error_occurred')
    if result == Gtk.PrintOperationResult.CANCEL:
        return False, None
    return True, _('print_success')


def _submit(app, printer, path, title, settings, setup, on_done):
    """Send the PDF at ``path`` to ``printer`` and report through ``on_done(ok, message)``."""
    state = {'open': True, 'timer': 0}
    _submitting.append(state)
    if app is not None:
        app.hold()  # closing the window must not lose the job

    def finish(ok, message):
        if not state['open']:
            return
        state['open'] = False
        _submitting.remove(state)
        if state['timer']:
            GLib.source_remove(state['timer'])
        on_done(ok, message)
        if app is not None:
            app.release()

    def sent(_job, *details):
        error = next((item for item in details if isinstance(item, GLib.Error)), None)
        finish(error is None, _('print_success') if error is None else _('print_start_failed').format(error.message))

    def send():
        try:
            state['job'] = Gtk.PrintJob.new(title, printer, settings, setup)
            state['job'].set_source_file(path)
            state['job'].send(sent)
        except GLib.Error as error:
            finish(False, _('print_start_failed').format(error.message))

    def no_answer():
        state['timer'] = 0
        finish(False, _('print_no_answer', printer.get_name()))
        return False

    def details(_printer, success):
        if state['open'] and 'job' not in state:
            send() if success else finish(False, _('print_no_answer', printer.get_name()))

    if printer.has_details():
        send()
    else:
        state['timer'] = GLib.timeout_add_seconds(PRINTER_TIMEOUT, no_answer)
        printer.connect('details-acquired', details)
        printer.request_details()


def print_document(parent_window, doc):
    """Run the system print dialog for a PDF document (advanced printer options)."""
    if not doc or doc.page_count == 0:
        return False, _("print_no_doc")

    print_op = Gtk.PrintOperation.new()
    if getattr(parent_window, '_print_settings', None):
        print_op.set_print_settings(parent_window._print_settings)
    if getattr(parent_window, '_page_setup', None):
        print_op.set_default_page_setup(parent_window._page_setup)

    print_op.set_n_pages(doc.page_count)
    print_op.set_unit(Gtk.Unit.POINTS)
    print_op.set_use_full_page(False)
    print_op.set_embed_page_setup(True)
    print_op.set_job_name("pdfLX Print")
    if hasattr(parent_window, 'current_page_index'):
        print_op.set_current_page(parent_window.current_page_index)

    def on_draw_page(operation, print_context, page_nr):
        try:
            draw_page(print_context.get_cairo_context(), doc.load_page(page_nr), print_context.get_width(),
                      print_context.get_height(), dpi=print_context.get_dpi_x() or MAX_PRINT_DPI)
        except Exception as e:
            logger.warning(f"Could not draw page {page_nr}: {e}")
            traceback.print_exc()

    def on_done(operation, result):
        if result == Gtk.PrintOperationResult.APPLY:
            parent_window._print_settings = operation.get_print_settings()
            parent_window._page_setup = operation.get_default_page_setup()

    print_op.connect("draw-page", on_draw_page)
    print_op.connect("done", on_done)

    try:
        result = print_op.run(Gtk.PrintOperationAction.PRINT_DIALOG, parent_window)
        if result == Gtk.PrintOperationResult.ERROR:
            return False, _("print_error_occurred")
        elif result == Gtk.PrintOperationResult.CANCEL:
            return False, None
        elif result == Gtk.PrintOperationResult.APPLY:
            return True, _("print_success")
        elif result == Gtk.PrintOperationResult.IN_PROGRESS:
            return True, _("print_in_progress")
        return True, None
    except Exception as e:
        logger.warning(f"Could not start printing: {e}")
        traceback.print_exc()
        return False, _("print_start_failed").format(e)
