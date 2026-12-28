"""Exercise real GTK focus lifetimes and page-based note interaction."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

_HOME=tempfile.mkdtemp(prefix='pdflx-test-home-')
# Share caches (fontconfig, icons) so the first script does not start cold.
if os.path.isdir(os.path.expanduser('~/.cache')):
    # Only the font cache is shared: the scripts write and clear page previews.
    os.mkdir(os.path.join(_HOME,'.cache'))
    os.symlink(os.path.expanduser('~/.cache/fontconfig'),os.path.join(_HOME,'.cache/fontconfig'))


def _environment(root):
    # A throwaway HOME keeps the scripts from editing the user's pdfLX settings.
    environment=dict(os.environ,G_DEBUG='fatal-criticals',PYTHONPATH=str(root),HOME=_HOME)
    for name in ('XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_STATE_HOME'):
        environment.pop(name,None)
    return environment


@unittest.skipUnless(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'),
                     'GTK interaction test requires a display')
class GtkReviewTests(unittest.TestCase):
    def test_document_operation_dialogs_and_workflows(self):
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_features_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('presentation, and node editing passed',result.stdout)

    def test_form_scripts_behaviour_and_buttons(self):
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_form_scripts_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('scripts toggle passed',result.stdout)

    def test_continuous_reader_scroll_mode(self):
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_continuous_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('mode switching passed',result.stdout)

    def test_highlight_tools_in_view_mode(self):
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_view_highlight_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('undo/redo, and save passed',result.stdout)

    def test_highlight_eraser_on_freehand_strokes(self):
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run([sys.executable,str(root/'tests/ui_highlight_eraser_smoke.py')],
                              cwd=root,env=_environment(root),capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('eraser cursor passed',result.stdout)

    def test_sticky_notes_move_in_edit_and_view_mode(self):
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run([sys.executable,str(root/'tests/ui_note_move_smoke.py')],
                              cwd=root,env=_environment(root),capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('open on click passed',result.stdout)

    def test_large_table_drag_and_resize(self):
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run([sys.executable,str(root/'tests/ui_table_drag_smoke.py')],
                              cwd=root,env=_environment(root),capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('frame drawing passed',result.stdout)

    def test_line_style_buttons_replace_nested_dropdowns(self):
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run([sys.executable,str(root/'tests/ui_line_style_smoke.py')],
                              cwd=root,env=_environment(root),capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('without nested drop-downs passed',result.stdout)

    def test_form_panel_generic_button_actions(self):
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run([sys.executable,str(root/'tests/ui_form_buttons_smoke.py')],
                              cwd=root,env=_environment(root),capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('each action passed',result.stdout)

    def test_view_mode_text_selection_and_clipboard(self):
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_reader_selection_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('fullscreen Ctrl+A passed',result.stdout)

    def test_reader_fullscreen_and_mouse_navigation(self):
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_navigation_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('Ctrl zoom passed',result.stdout)

    def test_sessions_saving_navigation_and_recovery(self):
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_session_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=90)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('clipboard, and recovery passed',result.stdout)

    def test_right_click_actions_cover_all_elements(self):
        try:
            import gi
        except ImportError:
            self.skipTest('GTK bindings required')
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_element_menu_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('properties passed',result.stdout)

    def test_text_boxes_grow_and_resize_on_the_page(self):
        try:
            import gi
        except ImportError:
            self.skipTest('GTK bindings required')
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_text_box_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('editing without duplicates passed',result.stdout)

    def test_loaded_pages_fit_and_tab_zoom_is_preserved(self):
        try:
            import gi
        except ImportError:
            self.skipTest('GTK bindings required')
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_fit_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('tab zoom is preserved',result.stdout)

    def test_notes_and_focus_lifetimes_without_gtk_criticals(self):
        try:
            import gi
        except ImportError:
            self.skipTest('GTK bindings required')
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_review_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('inline focus passed',result.stdout)

    def test_forms_and_bookmarks_can_be_used_from_the_page(self):
        try:
            import gi
        except ImportError:
            self.skipTest('GTK bindings required')
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_forms_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('bookmark navigation passed',result.stdout)

    def test_closed_side_panels_do_not_reserve_canvas_width(self):
        try:
            import gi
        except ImportError:
            self.skipTest('GTK bindings required')
        root=Path(__file__).resolve().parents[1]
        environment=_environment(root)
        result=subprocess.run([sys.executable,str(root/'tests/ui_layout_smoke.py')],
                              cwd=root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('use zero width',result.stdout)
