"""Jobs handed to a printer without the system dialog."""
import os
import unittest
from unittest.mock import patch

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import GLib, Gtk
import pymupdf

from pdflx import print_handler


class Window(Gtk.Window):
    pass


class Printer:
    """A printer that knows its details only after being asked, like a CUPS queue."""
    def __init__(self, answers=True):
        self.answers, self.known = answers, False

    def get_name(self): return 'office'
    def accepts_pdf(self): return True
    def has_details(self): return self.known
    def connect(self, _signal, handler): self.handler = handler

    def request_details(self):
        self.known = self.answers
        self.handler(self, self.answers)


class Job:
    error = None

    def __init__(self, title, printer, settings, setup):
        self.title, self.settings, self.setup = title, settings, setup

    @classmethod
    def new(cls, *args):
        cls.last = cls(*args)
        return cls.last

    def set_source_file(self, path): self.path = path

    def send(self, callback):
        with pymupdf.open(self.path) as pdf:
            self.pages = [(page.rect.width > page.rect.height, bool(page.get_images())) for page in pdf]
        callback(self, None, self.error)


def send(printer=None, **choices):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 90), 'one')
    doc.new_page(width=842, height=595).insert_text((72, 90), 'two')
    results = []
    job = dict(pages=[0, 1], printer=printer or Printer(), paper=Gtk.PaperSize.new('iso_a4'), name='a.pdf', **choices)
    with patch.object(print_handler.Gtk, 'PrintJob', Job):
        print_handler.run_print(Window(), doc, job, lambda *result: results.append(result))
    return results


class PrintJobTests(unittest.TestCase):
    def setUp(self):
        Job.error = Job.last = None

    def test_pages_copies_and_two_sided_reach_the_printer(self):
        results = send(copies=3, duplex=Gtk.PrintDuplex.VERTICAL)
        self.assertEqual([ok for ok, _message in results], [True])
        self.assertEqual([landscape for landscape, _drawn in Job.last.pages], [False, True])  # 3 copies are not 6 pages
        self.assertTrue(all(drawn for _landscape, drawn in Job.last.pages))
        self.assertEqual(Job.last.settings.get_n_copies(), 3)
        self.assertEqual(Job.last.settings.get('cups-sides'), 'two-sided-short-edge')
        self.assertFalse(os.path.exists(Job.last.path))
        self.assertEqual(print_handler._submitting, [])

    def test_a_refused_job_is_reported(self):
        Job.error = GLib.Error('Queue is stopped')
        ((ok, message),) = send()
        self.assertFalse(ok)
        self.assertIn('Queue is stopped', message)
        self.assertFalse(os.path.exists(Job.last.path))

    def test_an_unreachable_printer_is_reported(self):
        ((ok, message),) = send(Printer(answers=False))
        self.assertFalse(ok)
        self.assertIn('office', message)
        self.assertIsNone(Job.last)


if __name__ == '__main__':
    unittest.main()
