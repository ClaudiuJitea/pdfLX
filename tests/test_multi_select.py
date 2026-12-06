"""Select several canvas objects and move, nudge or delete them together."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from test_canvas_drag import CanvasHarness, PdfEditorWindow

if PdfEditorWindow:
    from gi.repository import Gdk
    from pdflx.models import EditableShape, EditableText
    from pdflx.object_group import ObjectGroup


def gesture(state=0):
    return SimpleNamespace(set_state=Mock(), get_current_event_state=lambda: state)


@unittest.skipUnless(PdfEditorWindow, 'GTK bindings are required')
class MultiSelectTests(unittest.TestCase):
    def window(self):
        first = EditableShape('rectangle', (100, 100, 150, 150), is_new=True, page_number=0)
        second = EditableShape('rectangle', (200, 100, 250, 150), is_new=True, page_number=0)
        text = EditableText(100, 300, 'Hello', baseline=318, page_number=0, is_new=True)
        text.bbox = (100, 300, 160, 330)
        window = CanvasHarness(first)
        self.addCleanup(window.doc.close)
        window.editable_shapes.append(second)
        window.editable_texts.append(text)
        window.selected_table = None
        # Page offsets: the harness canvas is 100 px wider and 80 px taller than the page.
        window.to_canvas = lambda x, y: (x + 50, y + 40)
        return window, first, second, text

    def test_selection_box_selects_objects_wholly_inside(self):
        window, first, second, text = self.window()
        x, y = window.to_canvas(90, 90)
        drag = gesture()
        window.on_drag_begin(drag, x, y)
        window.on_drag_update(drag, 170, 70)
        window.on_drag_end(drag, 170, 70)
        group = window.selected_table
        self.assertIsInstance(group, ObjectGroup)
        self.assertEqual(group.objects, [first, second])
        self.assertIsNone(window._selection_box)

    def test_extend_toggles_and_box_adds(self):
        window, first, second, text = self.window()
        window._set_object_selection([first])
        window._toggle_object_selection(205, 105)
        self.assertEqual(window.selected_table.objects, [first, second])
        window._toggle_object_selection(105, 105)
        self.assertIsNone(window.selected_table)
        self.assertIs(window.selected_shape, second)
        x, y = window.to_canvas(90, 290)
        drag = gesture(Gdk.ModifierType.SHIFT_MASK)
        window.on_drag_begin(drag, x, y)
        window.on_drag_update(drag, 100, 60)
        window.on_drag_end(drag, 100, 60)
        self.assertEqual(window.selected_table.objects, [second, text])

    def test_dragging_a_member_moves_the_group_in_one_undo_step(self):
        window, first, second, text = self.window()
        window._set_object_selection([first, second, text])
        x, y = window.to_canvas(120, 120)
        drag = gesture()
        window.on_drag_begin(drag, x, y)
        window.on_drag_update(drag, 30, 20)
        window.on_drag_end(drag, 30, 20)
        self.assertEqual(first.bbox, (130, 120, 180, 170))
        self.assertEqual(second.bbox, (230, 120, 280, 170))
        self.assertEqual(text.bbox, (130, 320, 190, 350))
        self.assertEqual(text.baseline, 338)
        window.undo_manager.undo()
        self.assertEqual(first.bbox, (100, 100, 150, 150))
        self.assertEqual(text.bbox, (100, 300, 160, 330))

    def test_extend_press_on_object_does_not_move_it(self):
        window, first, second, text = self.window()
        x, y = window.to_canvas(120, 120)
        drag = gesture(Gdk.ModifierType.CONTROL_MASK)
        window.on_drag_begin(drag, x, y)
        drag.set_state.assert_called_once()
        self.assertIsNone(window.dragged_object)


if __name__ == '__main__':
    unittest.main()
