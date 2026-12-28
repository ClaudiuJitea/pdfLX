"""Closing, saving, opening, navigation, clipboard, and drops in a real window."""
import os
import tempfile
import traceback
from pathlib import Path
from unittest.mock import patch

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk
import pymupdf as fitz

from pdflx import i18n, save_worker, session_memory, window_files
from pdflx.window import PdfEditorWindow

app = Adw.Application(application_id='org.pdflx.TestSession', flags=Gio.ApplicationFlags.NON_UNIQUE)
app.register()
Gtk.Settings.get_default().set_property('gtk-enable-animations', False)
loop = GLib.MainLoop()
folder = Path(tempfile.mkdtemp())
NONE, CTRL = Gdk.ModifierType(0), Gdk.ModifierType.CONTROL_MASK
ACCEPT, REJECT, CANCEL = Gtk.ResponseType.ACCEPT, Gtk.ResponseType.REJECT, Gtk.ResponseType.CANCEL


def spin(milliseconds=60):
    GLib.timeout_add(milliseconds, lambda: (loop.quit(), False)[1])
    loop.run()


def until(condition, seconds=8):
    for _attempt in range(int(seconds * 25)):
        if condition():
            return
        spin(40)
    raise AssertionError('timed out waiting for the window')


def make(name, pages=3):
    path = folder / name
    with fitz.open() as doc:
        for number in range(pages):
            doc.new_page().insert_text((72, 90), f'{name} page {number + 1}')
        doc.save(path)
    return str(path)


def new_window():
    window = PdfEditorWindow(application=app)
    window.present()
    spin(200)
    return window


def open_files(window, *files, page=None):
    window.open_paths(files, page)
    until(lambda: all((s := window.get_session_by_path(f)) and s.doc for f in files))
    until(lambda: all(s.pages_model.get_n_items() == s.doc.page_count for s in window.sessions if s.doc))


def modify(window, session, text='EDITED'):
    window.set_active_session(session)
    session.doc[0].insert_text((72, 300), text)
    window.document_modified = True
    window._update_ui_state()


def answers(*responses):
    """Answer the 'Save changes?' question; records which document was asked about."""
    asked, queue = [], list(responses)

    def respond(_window, name):
        asked.append(name)
        return queue.pop(0)
    return patch.object(window_files, 'show_save_changes_dialog', respond), asked


def key(window, keyval, state=NONE):
    return window.on_key_pressed(None, keyval, 0, state)


def text_of(path, page=0):
    with fitz.open(path) as doc:
        return doc[page].get_text()


def drawn(window):
    """Wait until the page area has been laid out (the off-screen display draws about once a second)."""
    page = window.doc[window.current_page_index].rect
    adjustment = window.pdf_scroll.get_vadjustment()
    until(lambda: adjustment.get_page_size() > 0 and adjustment.get_upper() >= int(page.height * window.zoom_level) - 1)


def dismiss(window):
    """Close the message on screen. libadwaita 1.5 ignores this while the message is still opening."""
    def gone():
        dialog = window.get_visible_dialog()
        if dialog is not None:
            dialog.force_close()
        return window.get_visible_dialog() is None
    until(gone)


def close_all(window):
    for session in window.sessions:
        session.is_modified = False
    window.close()
    spin()
    assert window not in app.get_windows()


def failed_save_keeps_the_document():
    window, path = new_window(), make('failing.pdf')
    open_files(window, path)
    session = window._active_session
    modify(window, session)
    failure = patch.object(window_files.pdf_handler, 'save_document', return_value=(False, 'No space left'))
    dialog, asked = answers(ACCEPT, ACCEPT)
    with dialog, failure:
        window.on_close_tab()
        spin()
        assert session in window.sessions and session.is_modified and session.doc
        assert window.get_visible_dialog() is not None, 'the failure must be reported'
        window.get_visible_dialog().force_close()
        spin()
        window.close()
        spin()
    assert window in app.get_windows() and session.is_modified
    assert asked == ['failing.pdf', 'failing.pdf']
    window.get_visible_dialog().force_close()
    close_all(window)


def cancel_forgets_earlier_answers():
    window, first, second = new_window(), make('one.pdf'), make('two.pdf')
    open_files(window, first, second)
    for session in window.sessions:
        modify(window, session)
    dialog, asked = answers(REJECT, CANCEL)
    with dialog:
        window.close()
        spin()
    assert asked == ['one.pdf', 'two.pdf'] and window in app.get_windows()
    assert all(session.is_modified for session in window.sessions), 'declined changes must still be marked unsaved'
    dialog, asked = answers(ACCEPT, REJECT)
    with dialog:
        window.close()
        spin()
    assert asked == ['one.pdf', 'two.pdf'] and window not in app.get_windows()
    assert 'EDITED' in text_of(first) and 'EDITED' not in text_of(second)


def closing_continues_after_naming_a_new_document():
    window = new_window()
    window.open_generated_document(fitz.open(make('source.pdf')), suggested_name='draft.pdf')
    target = folder / 'named.pdf'
    dialog, asked = answers(ACCEPT)

    def choose(_parent, _title, callback=None, **_options):
        GLib.timeout_add(20, lambda: callback(Gio.File.new_for_path(str(target))) and False)
    with dialog, patch.object(window_files, 'show_save_file_dialog', choose):
        window.close()
        spin(400)
    assert asked == ['draft.pdf'] and target.exists()
    assert window not in app.get_windows(), 'the window closes once the file was written'


def start_screen_keeps_documents_open():
    window, path = new_window(), make('home.pdf')
    open_files(window, path)
    modify(window, window._active_session)
    dialog, asked = answers()
    with dialog:
        window.go_to_welcome()
    assert not asked and window._active_session.is_modified and window._active_session.doc
    window._update_ui_state()
    assert window.stack.get_visible_child_name() == 'welcome'
    window.load_document(path)
    assert window.stack.get_visible_child_name() == 'editor'
    close_all(window)


def warns_when_the_file_changed_on_disk():
    window, path = new_window(), make('shared.pdf')
    open_files(window, path)
    modify(window, window._active_session)
    assert window.save_document(path)
    modify(window, window._active_session, 'AGAIN')
    spin(20)
    with fitz.open() as other:
        other.new_page().insert_text((72, 90), 'OTHER PROGRAM')
        other.save(path)
    with patch('pdflx.dialogs.ask', return_value='cancel') as ask:
        assert window.save_document(path) is False
        ask.assert_called_once()
    assert 'OTHER PROGRAM' in text_of(path) and window.document_modified
    with patch('pdflx.dialogs.ask', return_value='replace'):
        assert window.save_document(path) is True
    assert 'AGAIN' in text_of(path)
    elsewhere = make('elsewhere.pdf')
    open_files(window, elsewhere)
    assert window.save_document(path) is False, 'a file open in another tab is not replaced'
    assert window.get_visible_dialog() is not None
    dismiss(window)
    close_all(window)


def large_files_are_saved_in_the_background():
    window, path = new_window(), make('big.pdf')
    open_files(window, path)
    session = window._active_session
    modify(window, session)
    with patch.object(save_worker, 'LARGE_BYTES', 0):
        def meanwhile():
            assert session.saving and not window.save_button.get_sensitive()
            assert window.save_document(path) is False, 'one save at a time'
            session.doc[1].insert_text((72, 300), 'LATER')
            window.document_modified = True
            return False
        GLib.timeout_add(10, meanwhile)
        assert window.save_document(path) is True
        assert 'EDITED' in text_of(path) and 'LATER' not in text_of(path, 1)
        assert session.is_modified and window.save_button.get_sensitive(), 'later changes are still unsaved'
        assert window.save_document(path) is True and not session.is_modified
        assert 'LATER' in text_of(path, 1)

        other = make('other.pdf')
        open_files(window, other)
        modify(window, session, 'IN ANOTHER TAB')
        GLib.timeout_add(10, lambda: window.set_active_session(window.get_session_by_path(other)) and False)
        assert window.save_document(path) is True
        assert not session.is_modified and window.current_file_path == other

        modify(window, session, 'LAST')
        GLib.timeout_add(10, lambda: window.close() and False)
        assert window.save_document(path) is True
        until(lambda: window not in app.get_windows())
    assert 'LAST' in text_of(path), 'closing waits until the file is complete'


def tabs_are_reopened_at_the_next_start():
    files = [make('tab1.pdf'), make('tab2.pdf'), make('tab3.pdf')]
    protected = str(folder / 'protected.pdf')
    with fitz.open(files[0]) as doc:
        doc.save(protected, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw='', owner_pw='o')
    window = new_window()
    window.remembers_tabs = True
    open_files(window, *files)
    window.set_active_session(window.get_session_by_path(files[1]))
    close_all(window)
    assert i18n.get_setting('open_tabs') == {'files': files, 'active': files[1]}
    os.remove(files[2])
    window = new_window()
    window.remembers_tabs = True
    window.restore_tabs()
    until(lambda: all((s := window.get_session_by_path(f)) and s.doc for f in files[:2]))
    assert [s.pdf_path for s in window.sessions if s.doc] == files[:2]
    assert window.current_file_path == files[1] and window.get_visible_dialog() is None
    window.close_session(window.get_session_by_path(files[1]))
    spin()
    assert i18n.get_setting('open_tabs')['files'] == files[:1]
    close_all(window)
    i18n.set_setting('open_tabs', ['damaged'])
    window = new_window()
    window.restore_tabs()
    assert window.doc is None
    close_all(window)


def opening_several_files():
    window, files = new_window(), [make('a_b & c.pdf'), make('d.pdf', 6), make('e.pdf')]
    window.clear_recent_files()
    broken = folder / 'broken.pdf'
    broken.write_text('not a pdf')
    window.open_paths(files + [str(broken)])
    until(lambda: len([s for s in window.sessions if s.doc]) == 3 and not any(s.loading for s in window.sessions))
    assert [s.pdf_path for s in window.sessions] == files
    dismiss(window)
    assert window.recent_menu.get_n_items() == 3
    # Closing a tab while its file is being read must not bring it back.
    late = make('late.pdf')
    window.load_document(late)
    window.remove_session(window.get_session_by_path(late))
    spin(400)
    assert window.get_session_by_path(late) is None
    window.clear_recent_files()
    assert window.recent_files() == [] and window.recent_menu.get_n_items() == 1, 'an empty list says so'
    close_all(window)


def reading_position_and_navigation():
    window, path = new_window(), make('long.pdf', 40)
    window.load_document(path)
    until(lambda: window.doc)
    drawn(window)
    spin(200)
    assert window.pdf_scroll.get_vadjustment().get_value() == 0, 'a document opens at the top of the page'
    window._load_page(20)
    until(lambda: window.pages_model.get_n_items() == 40)
    spin(200)
    assert window.current_page_index == 20, 'loading the page list must not move the reader'
    assert key(window, Gdk.KEY_Home) and window.current_page_index == 0
    assert key(window, Gdk.KEY_End) and window.current_page_index == 39
    zoom = window.zoom_level
    assert window.view_mode and key(window, Gdk.KEY_plus, CTRL) and window.zoom_level > zoom
    assert key(window, Gdk.KEY_0, CTRL) and window.zoom_level == 1.0
    window._set_zoom(2.0)
    window.navigation.go_to(10)
    drawn(window)
    spin(120)
    adjustment = window.pdf_scroll.get_vadjustment()
    assert key(window, Gdk.KEY_Page_Down) and window.current_page_index == 10 and adjustment.get_value() > 0
    for _press in range(6):
        key(window, Gdk.KEY_Page_Down)
        spin(100)
    assert window.current_page_index > 10
    navigation = window.navigation
    navigation.page_entry.set_text('41')
    assert navigation._requested_page() is None and navigation.page_error.get_visible()
    navigation.page_entry.set_text('7')
    navigation._go_to_entered_page(None)
    assert window.current_page_index == 6 and not navigation.page_error.get_visible()
    window._set_zoom(1.75)
    window.on_close_tab()
    spin()
    stored = session_memory.recall_position(path)
    assert (stored['page'], stored['zoom'], stored['fit']) == (6, 1.75, ''), stored
    open_files(window, path)
    assert window.current_page_index == 6 and window.zoom_level == 1.75
    window.navigation.fit('page')
    spin(300)
    page = window.doc[6].rect
    assert page.height * window.zoom_level <= window.pdf_scroll.get_height()
    window.on_close_tab()
    i18n.set_setting('open_resume', False)
    i18n.set_setting('open_in_edit_mode', True)
    open_files(window, path)
    assert window.current_page_index == 0 and not window.view_mode
    window.on_close_tab()
    open_files(window, path, page=4)
    assert window.current_page_index == 4
    i18n.set_setting('open_resume', True)
    i18n.set_setting('open_in_edit_mode', False)
    close_all(window)


def clipboard_and_drops():
    window, path = new_window(), make('paste.pdf')
    open_files(window, path)
    assert window.features.editable() is False and window.paste_clipboard() is False
    window._toggle_view_edit_mode()
    before = len(window.editable_texts)
    window.get_clipboard().set('Pasted words')
    assert key(window, Gdk.KEY_v, CTRL)
    until(lambda: len(window.editable_texts) == before + 1)
    assert window.editable_texts[-1].text == 'Pasted words'
    window.undo_manager.undo()
    assert len(window.editable_texts) == before

    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 20))
    pixmap.clear_with(120)
    picture = folder / 'picture.png'
    pixmap.save(picture)
    window.get_clipboard().set_content(
        Gdk.ContentProvider.new_for_bytes('image/png', GLib.Bytes.new(picture.read_bytes())))
    assert key(window, Gdk.KEY_v, CTRL)
    until(lambda: len(window.editable_images) == 1)
    image = window.editable_images[0]
    assert abs((image.bbox[2] - image.bbox[0]) / (image.bbox[3] - image.bbox[1]) - 2) < .01
    window.selected_image = image
    assert window.copy_selection()
    assert window.get_clipboard().get_formats().contain_mime_type('image/png'), 'other apps can paste it'
    assert key(window, Gdk.KEY_v, CTRL)
    until(lambda: len(window.editable_images) == 2)
    window.undo_manager.undo()
    window.selected_image = window.editable_images[0]
    assert key(window, Gdk.KEY_Escape) and window.selected_image is None

    ok, area = window.pdf_scroll.compute_bounds(window)
    assert ok
    x, y = area.get_x() + area.get_width() / 2, area.get_y() + area.get_height() / 2
    assert window.on_drop(None, Gdk.FileList.new_from_list([Gio.File.new_for_path(str(picture))]), x, y)
    assert len(window.editable_images) == 2, 'an image dropped on the page is inserted'
    extra = make('extra.pdf', 2)
    with patch.object(window, '_offer_merge_or_open') as offer:
        assert window.on_drop(None, Gio.File.new_for_path(extra), x, y)
        offer.assert_called_once_with(extra)
    count = window.doc.page_count
    assert window.on_thumbnail_drop(None, Gio.File.new_for_path(extra), 0, 0)
    assert window.doc.page_count == count + 2
    dropped = [make('drop1.pdf'), make('drop2.pdf')]
    assert window.on_drop(None, Gdk.FileList.new_from_list([Gio.File.new_for_path(p) for p in dropped]), x, y)
    until(lambda: all(window.get_session_by_path(p) for p in dropped))
    until(lambda: not any(s.loading for s in window.sessions))
    close_all(window)


def preferences_and_recovery():
    from pdflx.preferences import PreferencesDialog
    window = new_window()
    dialog = PreferencesDialog(window)
    dialog.present(window)
    spin()
    dialog.scheme.set_selected(2)
    assert i18n.get_setting('color_scheme') == 'dark'
    assert Adw.StyleManager.get_default().get_dark()
    dialog.scheme.set_selected(0)
    dialog.confirm.set_active(False)
    assert i18n.get_setting('confirm_delete_objects') is False
    dialog.confirm.set_active(True)
    dialog.autosave.set_active(False)
    assert window.recovery.source is None and not dialog.minutes.get_sensitive()
    dialog.autosave.set_active(True)
    dialog.minutes.set_value(5)
    assert window.recovery.source and i18n.get_setting('autosave_minutes') == 5
    dialog.force_close()

    recovery = session_memory.recovery_dir()
    good, bad = recovery / 'good.pdf', recovery / 'bad.pdf'
    os.replace(make('good.pdf'), good)
    bad.write_text('damaged')
    for copy in (good, bad):
        copy.with_suffix('.json').write_text('{"title": "%s", "pid": 1}' % copy.name)
    with patch('pdflx.dialogs.alert', lambda *args, **_kwargs: args[-1]('recover')), \
            patch('pdflx.dialogs.message') as message:
        window._offer_recovery()
        spin(200)
    message.assert_called_once()
    assert window.doc and window._active_session.is_modified
    assert bad.exists() and not good.exists(), 'only copies that were opened are removed'
    assert window.recovery._paths(window._active_session)[0].exists(), 'the recovered work is protected again'
    close_all(window)


failed = 0
for step in (failed_save_keeps_the_document, cancel_forgets_earlier_answers,
             closing_continues_after_naming_a_new_document, start_screen_keeps_documents_open,
             warns_when_the_file_changed_on_disk, large_files_are_saved_in_the_background,
             tabs_are_reopened_at_the_next_start, opening_several_files, reading_position_and_navigation,
             clipboard_and_drops, preferences_and_recovery):
    try:
        step()
        print('ok', step.__name__, flush=True)
    except Exception:
        failed += 1
        print('FAILED', step.__name__, flush=True)
        traceback.print_exc()
if failed:
    raise SystemExit(1)
print('Sessions, saving, navigation, clipboard, and recovery passed', flush=True)
