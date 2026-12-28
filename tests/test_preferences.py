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

from pdflx import i18n, paths, pdf_handler, session_memory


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
        session_memory.forget_thumbnails()
        self.assertEqual(list(folder.iterdir()), [])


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

    def test_open_errors_name_the_problem(self):
        missing = str(self.home / 'gone.pdf')
        self.assertIn('does not exist', pdf_handler.load_pdf_document(missing)[1])
        text = self.home / 'notes.txt'
        text.write_text('hello')
        self.assertIn('not a PDF', pdf_handler.load_pdf_document(str(text))[1])


if __name__ == '__main__':
    unittest.main()
