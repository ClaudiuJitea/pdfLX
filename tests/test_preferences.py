"""Settings storage, private directories, file replacement, and session memory."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf as fitz

from gi.repository import GLib

from pdflx import i18n, paths, pdf_handler, save_worker, session_memory


class TemporaryHome(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        environment = {'HOME': folder.name, 'XDG_CONFIG_HOME': str(self.home / 'config'),
                       'XDG_CACHE_HOME': str(self.home / 'cache'), 'XDG_STATE_HOME': str(self.home / 'state')}
        patcher = patch.dict(os.environ, environment)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_pdf(self, name, pages=1):
        path = self.home / name
        with fitz.open() as doc:
            for number in range(pages):
                doc.new_page().insert_text((72, 90), f'page {number} ' * 20)
            doc.save(path)
        return path


class SettingsTests(TemporaryHome):
    def setUp(self):
        super().setUp()
        # Only this module's view of the settings changes; the shared module is restored.
        directory = paths.config_dir()
        for name, value in (('_CONFIG_DIR', directory), ('_CONFIG_FILE', directory / 'settings.json'),
                            ('_settings', {})):
            patcher = patch.object(i18n, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.file = directory / 'settings.json'

    def test_directories_follow_the_environment_and_ignore_relative_values(self):
        self.assertEqual(paths.config_dir(), self.home / 'config/pdflx')
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': 'relative'}):
            self.assertEqual(paths.config_dir(), self.home / '.config/pdflx')

    def test_settings_are_private_and_survive_a_reload(self):
        i18n.set_setting('color_scheme', 'dark')
        self.assertEqual(i18n._load_settings(), {'color_scheme': 'dark'})
        self.assertEqual(stat.S_IMODE(self.file.parent.stat().st_mode), 0o700)
        self.assertEqual(os.listdir(self.file.parent), ['settings.json'])

    def test_settings_of_older_versions_are_read_from_the_old_folder(self):
        old = self.home / '.config/pdflx'
        old.mkdir(parents=True)
        (old / 'settings.json').write_text('{"form_scripts": false}')
        self.assertEqual(i18n._load_settings(), {'form_scripts': False})

    def test_damaged_settings_are_kept_and_defaults_used(self):
        self.file.parent.mkdir(parents=True)
        for content in ('{"broken', '["a list"]'):
            self.file.write_text(content)
            with self.assertLogs('pdflx.i18n', 'WARNING'):
                self.assertEqual(i18n._load_settings(), {})
            self.assertEqual((self.file.parent / 'settings.json.damaged').read_text(), content)

    def test_a_failed_write_keeps_the_previous_file(self):
        i18n.set_setting('a', 1)
        with patch.object(paths.os, 'replace', side_effect=OSError('disk full')), \
                self.assertLogs('pdflx.i18n', 'WARNING'):
            i18n.set_setting('a', 2)
        self.assertEqual(json.loads(self.file.read_text()), {'a': 1})
        self.assertEqual(os.listdir(self.file.parent), ['settings.json'])

    def test_changing_a_returned_container_does_not_change_the_setting(self):
        i18n.set_setting('recent_opened_files', ['/a.pdf'])
        i18n.get_setting('recent_opened_files').append('/b.pdf')
        self.assertEqual(i18n.get_setting('recent_opened_files'), ['/a.pdf'])

    def test_opening_options_ignore_unknown_values(self):
        from pdflx import preferences
        self.assertEqual(preferences.opening_options(),
                         {'zoom': 'width', 'layout': 'page', 'resume': True, 'edit': False})
        i18n.set_setting('open_zoom', 'sideways')
        i18n.set_setting('open_layout', ['page'])
        self.assertEqual(preferences.opening_options()['zoom'], 'width')
        self.assertEqual(preferences.opening_options()['layout'], 'page')

    def test_reading_position_remembers_zoom_and_layout(self):
        session_memory.remember_position('/a.pdf', 4, 1.5, 'continuous', '')
        stored = session_memory.recall_position('/a.pdf')
        self.assertEqual((stored['page'], stored['zoom'], stored['mode'], stored['fit']), (4, 1.5, 'continuous', ''))
        session_memory.forget_positions()
        self.assertIsNone(session_memory.recall_position('/a.pdf'))


class ThumbnailTests(TemporaryHome):
    def test_only_the_newest_previews_are_kept_and_all_can_be_forgotten(self):
        folder = session_memory._cache_dir()
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        for number in range(session_memory.MAX_THUMBNAILS + 5):
            entry = folder / f'{number}.png'
            entry.write_bytes(b'')
            os.utime(entry, (number, number))
        session_memory.prune_thumbnails()
        self.assertEqual(len(list(folder.iterdir())), session_memory.MAX_THUMBNAILS)
        self.assertFalse((folder / '0.png').exists())
        recent = session_memory.thumbnail_path('/a.pdf')
        recent.write_bytes(b'')
        os.utime(recent, (0, 0))
        with patch.object(session_memory, 'get_setting', return_value=['/a.pdf']):
            session_memory.prune_thumbnails()
        self.assertTrue(recent.exists(), 'recent files keep their preview')
        session_memory.forget_thumbnails()
        self.assertEqual(list(folder.iterdir()), [])


class LauncherTests(unittest.TestCase):
    def test_only_the_old_pdflx_pin_is_renamed(self):
        from pdflx.desktop import renamed_pins
        self.assertEqual(renamed_pins(['a.desktop', 'pdflx.desktop', 'b.desktop']),
                         ['a.desktop', 'org.pdflx.Editor.desktop', 'b.desktop'])
        self.assertEqual(renamed_pins(['pdflx.desktop', 'org.pdflx.Editor.desktop']), ['org.pdflx.Editor.desktop'])
        self.assertIsNone(renamed_pins(['a.desktop']))


class RecoveryTests(TemporaryHome):
    def test_snapshot_reports_whether_the_copy_was_written(self):
        from pdflx.models import DocumentSession
        with patch.object(session_memory.GLib, 'timeout_add_seconds', return_value=0):
            manager = session_memory.RecoveryManager(SimpleNamespace(sessions=[]))
        session = DocumentSession(doc=fitz.open(self.make_pdf('a.pdf')), pdf_path=str(self.home / 'a.pdf'))
        self.assertFalse(manager.snapshot(session, wait=True), 'nothing to recover')
        session.is_modified = True
        self.assertTrue(manager.snapshot(session, wait=True))
        copy, _meta = manager._paths(session)
        with fitz.open(copy) as recovered:
            self.assertEqual(recovered.page_count, 1)
        manager.discard(session)
        self.assertFalse(copy.exists())


class SavingTests(TemporaryHome):
    def test_saving_keeps_permissions_and_symbolic_links(self):
        path = self.make_pdf('private.pdf')
        path.chmod(0o600)
        link = self.home / 'link.pdf'
        link.symlink_to(path)
        doc, error = pdf_handler.load_pdf_document(str(link))
        self.assertIsNone(error)
        doc[0].insert_text((72, 200), 'edited')
        self.assertEqual(pdf_handler.save_document(doc, str(link)), (True, None))
        self.assertTrue(link.is_symlink())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with fitz.open(path) as saved:
            self.assertIn('edited', saved[0].get_text())

    def test_changes_are_not_appended_to_a_file_that_was_rewritten(self):
        path = str(self.make_pdf('a.pdf', 3))
        doc, _error = pdf_handler.load_pdf_document(path)
        doc[0].insert_text((72, 200), 'FIRST')
        self.assertTrue(pdf_handler.can_save_incrementally(doc, path))
        self.assertTrue(pdf_handler.save_document(doc, path)[0])
        doc[1].insert_text((72, 200), 'SECOND')
        self.assertFalse(pdf_handler.can_save_incrementally(doc, path))
        self.assertFalse(pdf_handler.save_document(doc, path, incremental=True)[0])
        self.assertTrue(pdf_handler.save_document(doc, path)[0])
        with fitz.open(path) as saved:
            self.assertIn('FIRST', saved[0].get_text())
            self.assertIn('SECOND', saved[1].get_text())

    def test_changes_can_be_appended_repeatedly(self):
        path = str(self.make_pdf('a.pdf', 3))
        doc, _error = pdf_handler.load_pdf_document(path)
        for number, word in enumerate(('ONE', 'TWO', 'THREE')):
            revision = Path(path).read_bytes()
            doc[number].insert_text((72, 200), word)
            self.assertEqual(pdf_handler.save_document(doc, path, incremental=True), (True, None))
            self.assertTrue(Path(path).read_bytes().startswith(revision), 'earlier revisions stay intact')
        with fitz.open(path) as saved:
            self.assertFalse(saved.is_repaired)
            for number, word in enumerate(('ONE', 'TWO', 'THREE')):
                self.assertIn(word, saved[number].get_text())

    def test_appending_covers_every_kind_of_change(self):
        """Repeated appends must give the same document as the one being edited."""
        path = str(self.make_pdf('a.pdf', 4))
        with fitz.open(path) as doc:
            doc.set_toc([[1, 'Start', 1]])
            doc.save(self.home / 'protected.pdf', encryption=fitz.PDF_ENCRYPT_AES_256, user_pw='u', owner_pw='o')
        pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 30, 30))
        pixmap.clear_with(90)

        def field(doc):
            widget = fitz.Widget()
            widget.field_name, widget.field_type = 'name', fitz.PDF_WIDGET_TYPE_TEXT
            widget.rect, widget.field_value = fitz.Rect(300, 300, 400, 320), 'Ada'
            doc[0].add_widget(widget)
        steps = [lambda doc: doc[0].insert_image((300, 100, 400, 200), stream=pixmap.tobytes('jpeg')),
                 lambda doc: doc[1].add_highlight_annot((70, 80, 200, 95)), field,
                 lambda doc: doc.set_toc([[1, 'Other', 2]]), lambda doc: doc.delete_page(2),
                 lambda doc: doc.set_metadata({'title': 'New title'}), lambda doc: doc[0].set_rotation(90)]

        def content(doc):
            return ([(p.get_text(), p.rotation, bytes(p.get_pixmap(dpi=40).samples), len(list(p.annots())),
                      [w.field_value for w in p.widgets()]) for p in doc], doc.get_toc(), doc.metadata['title'])
        for source, password in ((path, ''), (str(self.home / 'protected.pdf'), 'o')):
            doc, error = pdf_handler.load_pdf_document(source, password) if password \
                else pdf_handler.load_pdf_document(source)
            self.assertIsNone(error)
            for step in steps:
                revision = Path(source).read_bytes()
                step(doc)
                self.assertEqual(pdf_handler.save_document(doc, source, incremental=True), (True, None))
                self.assertTrue(Path(source).read_bytes().startswith(revision))
                with fitz.open(source) as saved:
                    self.assertFalse(saved.is_repaired)
                    if password:
                        saved.authenticate(password)
                    self.assertEqual(content(saved), content(doc))

    def test_large_documents_are_written_by_another_process(self):
        path = str(self.make_pdf('large.pdf', 3))
        doc, _error = pdf_handler.load_pdf_document(path)
        doc[0].insert_text((72, 200), 'EDITED')
        ticks = []
        with patch.object(save_worker, 'LARGE_BYTES', 0), \
                patch.object(save_worker, 'write_compact', side_effect=AssertionError('written in this process')):
            GLib.timeout_add(5, lambda: ticks.append(1) or len(ticks) < 1000)
            self.assertEqual(pdf_handler.save_document(doc, path, on_background=lambda: None), (True, None))
        self.assertGreater(len(ticks), 2, 'the main loop runs meanwhile')
        with fitz.open(path) as saved:
            self.assertIn('EDITED', saved[0].get_text())

    def test_a_save_process_that_fails_or_cannot_start(self):
        path = str(self.make_pdf('large.pdf'))
        doc, _error = pdf_handler.load_pdf_document(path)
        doc[0].insert_text((72, 200), 'EDITED')
        before = Path(path).read_bytes()
        with patch.object(save_worker, 'LARGE_BYTES', 0):
            with patch.object(save_worker, '_run_worker', return_value='No space left on device'):
                self.assertEqual(pdf_handler.save_document(doc, path, on_background=lambda: None),
                                 (False, 'No space left on device'))
            self.assertEqual(Path(path).read_bytes(), before)
            with patch.object(save_worker.sys, 'executable', '/nonexistent'), \
                    self.assertLogs('pdflx.save_worker', 'WARNING'):
                self.assertEqual(pdf_handler.save_document(doc, path, on_background=lambda: None), (True, None))
        with fitz.open(path) as saved:
            self.assertIn('EDITED', saved[0].get_text())

    def test_open_errors_name_the_problem(self):
        missing = str(self.home / 'gone.pdf')
        self.assertIn('does not exist', pdf_handler.load_pdf_document(missing)[1])
        text = self.home / 'notes.txt'
        text.write_text('hello')
        self.assertIn('not a PDF', pdf_handler.load_pdf_document(str(text))[1])


if __name__ == '__main__':
    unittest.main()
