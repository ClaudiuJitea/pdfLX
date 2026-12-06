"""A hand-picked set of canvas objects that move, resize and delete together."""
from .models import EditableShape, EditableStroke, EditableText
from .table_creation import TableSelection


class ObjectGroup(TableSelection):
    """Multiple selection made with Shift/Ctrl+click or a selection box.

    It shares the table selection's gestures: one box, move and corner
    resize as a whole, Delete removes every member, and one undo step.
    """

    @property
    def bbox(self):
        boxes = [obj.bbox for obj in self.objects if obj.bbox]
        return (min(box[0] for box in boxes), min(box[1] for box in boxes),
                max(box[2] for box in boxes), max(box[3] for box in boxes))

    def contains(self, obj):
        return any(obj is member for member in self.objects)

    def transform(self, states, start_bbox, new_bbox):
        """Map every member from the gesture's initial geometry onto new_bbox."""
        x0, y0, x1, y1 = start_bbox
        nx0, ny0, nx1, ny1 = new_bbox
        sx = (nx1 - nx0) / (x1 - x0) if x1 > x0 else 1.0
        sy = (ny1 - ny0) / (y1 - y0) if y1 > y0 else 1.0
        scale = min(sx, sy)

        def point(px, py):
            return nx0 + (px - x0) * sx, ny0 + (py - y0) * sy

        for obj, state in zip(self.objects, states):
            bx0, by0, bx1, by1 = state['bbox']
            obj.bbox = (*point(bx0, by0), *point(bx1, by1))
            obj.x, obj.y = obj.bbox[:2]
            if isinstance(obj, EditableText):
                obj.font_size = state['font_size'] * scale
                if state.get('baseline') is not None:
                    obj.baseline = point(0, state['baseline'])[1]
            elif isinstance(obj, EditableStroke):
                obj.points = [point(px, py) for px, py in state['points']]
                obj.stroke_width = state['stroke_width'] * scale
                obj.recalculate_bbox()
            elif isinstance(obj, EditableShape):
                obj.stroke_width = state['stroke_width'] * scale
