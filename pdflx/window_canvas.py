"""Drawing the page, zoom, scrolling, and hit testing."""
from .i18n import _
import cairo
import math
import re
from gi.repository import Gtk, GLib, Gdk, GdkPixbuf, Graphene, Pango, PangoCairo
from . import navigation, theme
from . import pdf_handler
from .models import EditableText, EditableImage, EditableShape, EditableStroke
from .table_creation import TableSelection
from .object_group import ObjectGroup
from . import text_geometry
import logging
try:
    import pymupdf as fitz
except ImportError:
    import fitz

logger = logging.getLogger(__name__)


class CanvasMixin:
    """Part of PdfEditorWindow; see window.py."""

    def _update_scroll_mode_icon(self,continuous):
        self.scroll_mode_button.set_icon_name('editor-continuous-scroll-symbolic' if continuous else 'editor-page-scroll-symbolic')
        self.scroll_mode_button.get_child().set_pixel_size(20)
        current=_("scroll_continuous") if continuous else _("scroll_page")
        next_mode=_("scroll_page") if continuous else _("scroll_continuous")
        self.scroll_mode_button.set_tooltip_text(_("scroll_switch_tip").format(current,next_mode))

    def _on_scroll_mode_changed(self,button,param=None):
        if getattr(self,'_sync_scroll_mode',False) or not self.doc:
            return
        if self.inline_editor_widget is not None:
            self._apply_and_hide_editor(force_apply=True)
        self._active_session.scroll_mode='continuous' if button.get_active() else 'page'
        if self._active_session.fit_to_view:
            self._schedule_fit_document(self._active_session)
        self._update_scroll_mode_icon(button.get_active())
        self._page_scroll_delta=0
        self.continuous_view.sync()

    def _on_canvas_scrolled(self, adjustment):
        # Region-rendered pages only hold the tiles around the old viewport.
        if self.doc and pdf_handler.page_is_large(self.doc, self.current_page_index, self.zoom_level):
            self.pdf_view.queue_draw()

    def _visible_page_pixels(self, page_offset_x, page_offset_y):
        """Visible part of the displayed page, in page device pixels, or None."""
        ok, bounds = self.pdf_view.compute_bounds(self.pdf_scroll)
        if not ok:
            return None
        left, top = -bounds.get_x() - page_offset_x, -bounds.get_y() - page_offset_y
        width, height = self.pdf_scroll.get_width(), self.pdf_scroll.get_height()
        if width <= 0 or height <= 0:
            return None
        return (max(0, left), max(0, top), max(0, left + width), max(0, top + height))

    def draw_pdf_page(self, area, cr, width, height):
        """Draw PDF page."""
        if not self.doc or self.current_pdf_page_width <= 0:
            cr.set_source_rgb(*theme.canvas_rgb())
            cr.paint()
            return

        page_w = self.current_pdf_page_width
        page_h = self.current_pdf_page_height
        page_offset_x = max(0, (width - page_w) / 2.0)
        page_offset_y = max(0, (height - page_h) / 2.0)

        cr.set_source_rgb(*theme.canvas_rgb())
        cr.paint()
        theme.draw_page_shadow(cr, page_offset_x, page_offset_y, page_w, page_h)

        cr.save()
        cr.translate(page_offset_x, page_offset_y)
        preview_doc = getattr(self, '_inline_editor_preview_doc', None)
        stamp_preview = self.stamp_interaction.preview_doc
        render_doc = (stamp_preview or getattr(self, '_table_preview_doc', None) or
                      (preview_doc if preview_doc and self.inline_editor_widget else self.doc))
        render_page = 0 if render_doc is preview_doc else self.current_page_index
        region = None
        if pdf_handler.page_is_large(render_doc, render_page, self.zoom_level):
            # Very large zoomed pages: rasterize only the tiles around the viewport.
            visible = self._visible_page_pixels(page_offset_x, page_offset_y)
            if visible:
                region = pdf_handler.get_page_region_surface(render_doc, render_page, self.zoom_level, visible)
        if region:
            surface, region_x, region_y = region
            cr.set_source_surface(surface, region_x, region_y)
            cr.paint()
        else:
            cached_surf = pdf_handler.get_page_cairo_surface(render_doc, render_page, self.zoom_level)
            if cached_surf:
                cr.set_source_surface(cached_surf, 0, 0)
                cr.paint()
            else:
                pdf_handler.draw_page_to_cairo(cr, render_doc, render_page, self.zoom_level)
        cr.restore()

        page = self.doc[self.current_page_index]
        page_rot = page.rotation % 360
        cr.save()
        cr.translate(page_offset_x, page_offset_y)
        cr.scale(self.zoom_level, self.zoom_level)
        if page_rot != 0:
            mat = page.rotation_matrix
            cr.transform(cairo.Matrix(mat.a, mat.b, mat.c, mat.d, mat.e, mat.f))

        if self.dragged_object:
            if self.dragged_object.original_bbox:
                orig_x1, orig_y1, orig_x2, orig_y2 = self.dragged_object.original_bbox
                cr.save()
                cr.set_source_rgba(0.85, 0.85, 0.85, 0.55)
                cr.rectangle(orig_x1, orig_y1, orig_x2 - orig_x1, orig_y2 - orig_y1)
                cr.fill()
                cr.set_source_rgba(0.5, 0.5, 0.5, 0.7)
                cr.set_line_width(1.5 / self.zoom_level)
                cr.set_dash([4.0 / self.zoom_level, 3.0 / self.zoom_level])
                cr.rectangle(orig_x1, orig_y1, orig_x2 - orig_x1, orig_y2 - orig_y1)
                cr.stroke()
                cr.set_dash([])
                cr.restore()

            x1, y1, x2, y2 = self.dragged_object.bbox
            ghost_x = x1
            ghost_y = y1
            ghost_w = x2 - x1
            ghost_h = y2 - y1

            cr.save()
            rot = getattr(self.dragged_object, 'rotation', 0.0) % 360.0
            if rot != 0.0:
                cx = ghost_x + ghost_w / 2.0
                cy = ghost_y + ghost_h / 2.0
                cr.translate(cx, cy)
                cr.rotate(math.radians(rot))
                cr.translate(-cx, -cy)
            if isinstance(self.dragged_object, EditableImage) and self.dragged_object.image_bytes:
                try:
                    from .image_editing import drag_preview
                    png, padding = drag_preview(self.dragged_object)
                    loader = GdkPixbuf.PixbufLoader.new()
                    loader.write(png)
                    loader.close()
                    pixbuf = loader.get_pixbuf()
                    if pixbuf and ghost_w > 0 and ghost_h > 0:
                        cr.save()
                        cr.translate(ghost_x-padding, ghost_y-padding)
                        cr.scale((ghost_w+2*padding) / pixbuf.get_width(),
                                 (ghost_h+2*padding) / pixbuf.get_height())
                        Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
                        cr.paint_with_alpha(0.6)
                        cr.restore()
                except Exception as e:
                    cr.set_source_rgba(0.2, 0.5, 0.8, 0.5)
                    cr.rectangle(ghost_x, ghost_y, ghost_w, ghost_h)
                    cr.fill()
            elif isinstance(self.dragged_object, EditableText):
                layout = PangoCairo.create_layout(cr)
                font_desc_str = f"{self.dragged_object.font_family_base} {self.dragged_object.font_size}"
                if self.dragged_object.is_bold: font_desc_str += " Bold"
                if self.dragged_object.is_italic: font_desc_str += " Italic"

                font_desc = Pango.FontDescription(font_desc_str)
                font_desc.set_absolute_size(int(self.dragged_object.font_size * Pango.SCALE))
                layout.set_font_description(font_desc)
                layout.set_text(self.dragged_object.text, -1)
                align = getattr(self.dragged_object, 'alignment', 'left')
                if ghost_w > 0:
                    nat_pw, _ = layout.get_size()
                    w_to_set = max(ghost_w, nat_pw / Pango.SCALE)
                    layout.set_width(int(w_to_set * Pango.SCALE))
                    if align == 'center':
                        layout.set_alignment(Pango.Alignment.CENTER)
                    elif align == 'right':
                        layout.set_alignment(Pango.Alignment.RIGHT)
                    elif align == 'justify':
                        layout.set_justify(True)

                r, g, b = self.dragged_object.color
                cr.set_source_rgba(r, g, b, 0.6)
                
                attr_list = Pango.AttrList()
                
                for match in re.finditer(r'(https?://[^\s]+|www\.[^\s]+)', self.dragged_object.text):
                    start_byte = len(self.dragged_object.text[:match.start()].encode('utf-8'))
                    end_byte = len(self.dragged_object.text[:match.end()].encode('utf-8'))
                    
                    color_attr = Pango.attr_foreground_new(0, int(0.33*65535), int(0.8*65535))
                    color_attr.start_index = start_byte
                    color_attr.end_index = end_byte
                    attr_list.insert(color_attr)
                    
                    underline_attr = Pango.attr_underline_new(Pango.Underline.SINGLE)
                    underline_attr.start_index = start_byte
                    underline_attr.end_index = end_byte
                    attr_list.insert(underline_attr)
                
                if getattr(self.dragged_object, 'is_underline', False):
                    attr_list.insert(Pango.attr_underline_new(Pango.Underline.SINGLE))
                if getattr(self.dragged_object, 'is_strikethrough', False):
                    attr_list.insert(Pango.attr_strikethrough_new(True))
                
                layout.set_attributes(attr_list)
                
                cr.move_to(ghost_x, ghost_y)
                PangoCairo.show_layout(cr, layout)
            elif isinstance(self.dragged_object, EditableShape):
                from .shape_geometry import draw_cairo
                draw_cairo(cr, self.dragged_object, (ghost_x, ghost_y, ghost_x + ghost_w, ghost_y + ghost_h),
                           alpha=0.6, rotate=False)
            elif isinstance(self.dragged_object, EditableStroke):
                r, g, b = self.dragged_object.stroke_color
                cr.set_source_rgba(r, g, b, 0.6)
                cr.set_line_width(self.dragged_object.stroke_width)
                is_hl = getattr(self.dragged_object, 'tool_type', None) in ("highlighter", EditableStroke.TOOL_HIGHLIGHTER) or self.dragged_object.stroke_width >= 8.0
                if is_hl:
                    cr.set_line_cap(cairo.LINE_CAP_SQUARE)
                    cr.set_line_join(cairo.LINE_JOIN_BEVEL)
                else:
                    cr.set_line_cap(cairo.LINE_CAP_ROUND)
                    cr.set_line_join(cairo.LINE_JOIN_ROUND)
                if len(self.dragged_object.points) == 1:
                    px, py = self.dragged_object.points[0]
                    rad = max(self.dragged_object.stroke_width / 2.0, 1.0 / self.zoom_level)
                    if is_hl:
                        cr.rectangle(px - rad, py - rad, rad * 2.0, rad * 2.0)
                    else:
                        cr.arc(px, py, rad, 0, 2 * math.pi)
                    cr.fill()
                elif self.dragged_object.points:
                    p0 = self.dragged_object.points[0]
                    cr.move_to(p0[0], p0[1])
                    for pt in self.dragged_object.points[1:]:
                        cr.line_to(pt[0], pt[1])
                    cr.stroke()
            cr.restore()
            
        for text_obj in self.editable_texts:
            if text_obj.page_number != self.current_page_index:
                continue
            if text_obj is self.inline_editor_text_obj:
                continue
            if not text_obj.is_new:
                continue 
            if getattr(text_obj, 'is_baked', False) and not self._is_table_preview_member(text_obj):
                continue
            if text_obj is self.dragged_object:
                continue
            if not text_obj.bbox or not text_obj.text:
                continue
            x1, y1, x2, y2 = text_obj.bbox
            draw_x = x1
            draw_y = y1
            cr.save()
            rot = getattr(text_obj, 'rotation', 0.0) % 360.0
            if rot != 0.0:
                cx = draw_x + (x2 - x1) / 2.0
                cy = draw_y + (y2 - y1) / 2.0
                cr.translate(cx, cy)
                cr.rotate(math.radians(rot))
                cr.translate(-cx, -cy)
            layout = PangoCairo.create_layout(cr)
            font_family = f"{text_obj.font_family_base}, DejaVu Sans, FreeSans, sans-serif"
            font_desc = Pango.FontDescription.from_string(font_family)
            if text_obj.is_bold: font_desc.set_weight(Pango.Weight.BOLD)
            if text_obj.is_italic: font_desc.set_style(Pango.Style.ITALIC)
            font_desc.set_absolute_size(int(text_obj.font_size * Pango.SCALE))
            layout.set_font_description(font_desc)
            layout.set_text(text_obj.text, -1)
            align = getattr(text_obj, 'alignment', 'left')
            box_w = (x2 - x1)
            if box_w > 0:
                nat_pw, _ = layout.get_size()
                w_to_set = max(box_w, nat_pw / Pango.SCALE)
                layout.set_width(int(w_to_set * Pango.SCALE))
                if align == 'center':
                    layout.set_alignment(Pango.Alignment.CENTER)
                elif align == 'right':
                    layout.set_alignment(Pango.Alignment.RIGHT)
                elif align == 'justify':
                    layout.set_justify(True)
            r, g, b = text_obj.color
            cr.set_source_rgba(r, g, b, 1.0)
            
            attr_list = Pango.AttrList()
            
            for match in re.finditer(r'(https?://[^\s]+|www\.[^\s]+)', text_obj.text):
                start_byte = len(text_obj.text[:match.start()].encode('utf-8'))
                end_byte = len(text_obj.text[:match.end()].encode('utf-8'))
                
                color_attr = Pango.attr_foreground_new(0, int(0.33*65535), int(0.8*65535))
                color_attr.start_index = start_byte
                color_attr.end_index = end_byte
                attr_list.change(color_attr)
                
                underline_attr = Pango.attr_underline_new(Pango.Underline.SINGLE)
                underline_attr.start_index = start_byte
                underline_attr.end_index = end_byte
                attr_list.change(underline_attr)
            
            if getattr(text_obj, 'is_underline', False):
                u_attr = Pango.attr_underline_new(Pango.Underline.SINGLE)
                u_attr.start_index = 0
                u_attr.end_index = 65535 
                attr_list.change(u_attr)
            if getattr(text_obj, 'is_strikethrough', False):
                s_attr = Pango.attr_strikethrough_new(True)
                s_attr.start_index = 0
                s_attr.end_index = 65535
                attr_list.change(s_attr)
            
            if not self.view_mode and self.selected_text == text_obj and getattr(self, 'word_selection_mode', False):
                if hasattr(self, 'selected_word_start_char') and hasattr(self, 'selected_word_end_char'):
                    start_byte = len(text_obj.text[:self.selected_word_start_char].encode('utf-8'))
                    end_byte = len(text_obj.text[:self.selected_word_end_char].encode('utf-8'))
                    
                    bg_attr = Pango.attr_background_new(int(0.2*65535), int(0.6*65535), int(1.0*65535))
                    bg_attr.start_index = start_byte
                    bg_attr.end_index = end_byte
                    attr_list.insert(bg_attr)
                    
                    fg_attr = Pango.attr_foreground_new(65535, 65535, 65535)
                    fg_attr.start_index = start_byte
                    fg_attr.end_index = end_byte
                    attr_list.insert(fg_attr)
            
            layout.set_attributes(attr_list)
            cr.move_to(draw_x, draw_y)
            PangoCairo.show_layout(cr, layout)
            cr.restore()

        for shape in self.editable_shapes:
            if shape.page_number != self.current_page_index:
                continue
            if getattr(shape, 'is_baked', False) and not self._is_table_preview_member(shape):
                continue
            if shape is self.dragged_object:
                continue
            
            x1, y1, x2, y2 = shape.bbox
            draw_x = x1
            draw_y = y1
            draw_w = x2 - x1
            draw_h = y2 - y1
            
            if abs(draw_w) < 1.0 or abs(draw_h) < 1.0:
                continue
            from .shape_geometry import draw_cairo
            draw_cairo(cr, shape)

        if hasattr(self,"form_tools"):
            self.form_tools.draw_fields(cr)
        if getattr(self,'_object_guides',None) and self.dragged_object is not None:
            from .form_builder import draw_guides
            draw_guides(cr,self._object_guides,self.doc[self.current_page_index].rect,self.zoom_level)
        if hasattr(self,'measure_tool'):
            self.measure_tool.draw(cr)
        if getattr(self,'node_tool',None):
            self.node_tool.draw(cr)
        self.stamp_interaction.draw(cr)
        placement=getattr(self,'_certificate_placement',None)
        if placement:placement.draw(cr)
        if self.temp_shape:
            from .shape_geometry import draw_cairo
            draw_cairo(cr, self.temp_shape, alpha=0.7)

        if self.temp_image_bbox:
            x1, y1, x2, y2 = self.temp_image_bbox
            draw_x = x1
            draw_y = y1
            draw_w = x2 - x1
            draw_h = y2 - y1

            style_context = area.get_style_context()
            found_img, img_rgba = style_context.lookup_color("accent_color")
            if not found_img:
                found_img, img_rgba = style_context.lookup_color("theme_selected_bg_color")
            if not found_img:
                img_rgba = Gdk.RGBA()
                img_rgba.parse("#3584e4")

            cr.set_source_rgba(img_rgba.red, img_rgba.green, img_rgba.blue, 0.25)
            cr.rectangle(draw_x, draw_y, draw_w, draw_h)
            cr.fill()

            cr.set_source_rgba(img_rgba.red, img_rgba.green, img_rgba.blue, 0.85)
            cr.set_line_width(2.0 / self.zoom_level)
            cr.set_dash([5.0 / self.zoom_level, 4.0 / self.zoom_level])
            cr.rectangle(draw_x, draw_y, draw_w, draw_h)
            cr.stroke()
            cr.set_dash([])

        # Render editable strokes on current page
        for stroke in getattr(self, 'editable_strokes', []):
            if getattr(stroke, 'page_number', None) != self.current_page_index:
                continue
            if getattr(stroke, 'is_baked', False):
                continue
            if stroke is self.dragged_object:
                continue
            cr.save()
            rot = getattr(stroke, 'rotation', 0.0) % 360.0
            if rot != 0.0 and stroke.bbox:
                sx1, sy1, sx2, sy2 = stroke.bbox
                cx = (sx1 + sx2) / 2.0
                cy = (sy1 + sy2) / 2.0
                cr.translate(cx, cy)
                cr.rotate(math.radians(rot))
                cr.translate(-cx, -cy)
            r, g, b = stroke.stroke_color
            opacity = getattr(stroke, 'opacity', 1.0)
            cr.set_source_rgba(r, g, b, opacity)
            cr.set_line_width(stroke.stroke_width)
            is_hl = getattr(stroke, 'tool_type', None) in ("highlighter", EditableStroke.TOOL_HIGHLIGHTER) or stroke.stroke_width >= 8.0
            if is_hl:
                cr.set_line_cap(cairo.LINE_CAP_SQUARE)
                cr.set_line_join(cairo.LINE_JOIN_BEVEL)
            else:
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
                cr.set_line_join(cairo.LINE_JOIN_ROUND)

            if len(stroke.points) == 1:
                px, py = stroke.points[0]
                rad = max(stroke.stroke_width / 2.0, 1.0 / self.zoom_level)
                if is_hl:
                    cr.rectangle(px - rad, py - rad, rad * 2.0, rad * 2.0)
                else:
                    cr.arc(px, py, rad, 0, 2 * math.pi)
                cr.fill()
            else:
                p0 = stroke.points[0]
                cr.move_to(p0[0], p0[1])
                for pt in stroke.points[1:]:
                    cr.line_to(pt[0], pt[1])
                cr.stroke()
            cr.restore()

        # Render live drawing temp stroke
        if getattr(self, 'temp_stroke', None) and self.temp_stroke.points:
            cr.save()
            r, g, b = self.temp_stroke.stroke_color
            opacity = getattr(self.temp_stroke, 'opacity', 1.0)
            cr.set_source_rgba(r, g, b, opacity)
            cr.set_line_width(self.temp_stroke.stroke_width)
            is_hl = getattr(self.temp_stroke, 'tool_type', None) in ("highlighter", EditableStroke.TOOL_HIGHLIGHTER) or self.tool_mode == "highlighter" or self.temp_stroke.stroke_width >= 8.0
            if is_hl:
                cr.set_line_cap(cairo.LINE_CAP_SQUARE)
                cr.set_line_join(cairo.LINE_JOIN_BEVEL)
            else:
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
                cr.set_line_join(cairo.LINE_JOIN_ROUND)

            if len(self.temp_stroke.points) == 1:
                px, py = self.temp_stroke.points[0]
                rad = max(self.temp_stroke.stroke_width / 2.0, 1.0 / self.zoom_level)
                if is_hl:
                    cr.rectangle(px - rad, py - rad, rad * 2.0, rad * 2.0)
                else:
                    cr.arc(px, py, rad, 0, 2 * math.pi)
                cr.fill()
            else:
                p0 = self.temp_stroke.points[0]
                cr.move_to(p0[0], p0[1])
                for pt in self.temp_stroke.points[1:]:
                    cr.line_to(pt[0], pt[1])
                cr.stroke()
                from .shape_geometry import stroke_ends
                _points, heads = stroke_ends(self.temp_stroke.points, self.temp_stroke.stroke_width,
                                             getattr(self.temp_stroke, 'arrow_start', False),
                                             getattr(self.temp_stroke, 'arrow_end', False))
                for head in heads:
                    cr.move_to(*head[0])
                    for point in head[1:]:
                        cr.line_to(*point)
                    cr.close_path()
                    cr.fill()
            cr.restore()

        if getattr(self, '_erase_drag', None):
            (sx, sy), (ex, ey) = self._erase_drag
            corners = [self._visual_to_unrotated_page_coords(x, y) for x, y in ((sx, sy), (ex, sy), (ex, ey), (sx, ey))]
            cr.save()
            cr.move_to(*corners[0])
            for corner in corners[1:]:
                cr.line_to(*corner)
            cr.close_path()
            cr.set_source_rgba(0.88, 0.11, 0.14, 0.12)
            cr.fill_preserve()
            cr.set_source_rgba(0.88, 0.11, 0.14, 0.85)
            cr.set_line_width(1.5 / self.zoom_level)
            cr.set_dash([4.0 / self.zoom_level, 3.0 / self.zoom_level])
            cr.stroke()
            cr.restore()

        box = getattr(self, '_selection_box', None)
        if box:
            (sx, sy), (ex, ey), _kept = box
            corners = [self._visual_to_unrotated_page_coords(x, y) for x, y in ((sx, sy), (ex, sy), (ex, ey), (sx, ey))]
            accent = self._accent_rgba(area)
            cr.save()
            cr.move_to(*corners[0])
            for corner in corners[1:]:
                cr.line_to(*corner)
            cr.close_path()
            cr.set_source_rgba(accent.red, accent.green, accent.blue, 0.12)
            cr.fill_preserve()
            cr.set_source_rgba(accent.red, accent.green, accent.blue, 0.9)
            cr.set_line_width(1.0 / self.zoom_level)
            cr.stroke()
            cr.restore()

        group = getattr(self, 'selected_table', None)
        if isinstance(group, ObjectGroup):
            accent = self._accent_rgba(area)
            cr.save()
            cr.set_source_rgba(accent.red, accent.green, accent.blue, 0.8)
            cr.set_line_width(1.0 / self.zoom_level)
            cr.set_dash([3.0 / self.zoom_level, 2.0 / self.zoom_level])
            for member in group.objects:
                if member.bbox:
                    mx0, my0, mx1, my1 = member.bbox
                    cr.rectangle(mx0, my0, mx1 - mx0, my1 - my0)
            cr.stroke()
            cr.restore()

        selected_obj = getattr(self, 'selected_table', None) or self.selected_text or self.selected_image or self.selected_shape or self.selected_stroke
        if selected_obj and not self.dragged_object:
            is_image = isinstance(selected_obj, EditableImage)
            style_context = area.get_style_context()
            color_name = "accent_color"
            default_color = "#3584e4"

            found, rgba = style_context.lookup_color("accent_color")
            if not found:
                found, rgba = style_context.lookup_color("theme_selected_bg_color")
            if not found:
                rgba = Gdk.RGBA()
                rgba.parse("#3584e4")

            x1, y1, x2, y2 = selected_obj.bbox
            editing_text = selected_obj is self.inline_editor_text_obj
            if editing_text and getattr(self,'_inline_editor_bounds',None):
                x1,y1,x2,y2=self._inline_editor_bounds
            if getattr(self, 'word_selection_mode', False) and hasattr(self, 'selected_word_start_char') and isinstance(selected_obj, EditableText):
                x1, y1, x2, y2 = text_geometry.selection_bounds(
                    self.doc, selected_obj, self.selected_word_start_char, self.selected_word_end_char)

            padding = 3.0 / self.zoom_level
            rect_x = x1 - padding
            rect_y = y1 - padding
            rect_w = (x2 - x1) + (2 * padding)
            rect_h = (y2 - y1) + (2 * padding)

            cr.save()
            rot = getattr(selected_obj, 'rotation', 0.0) % 360.0
            if editing_text:
                rot=0
            if rot != 0.0:
                cx = rect_x + rect_w / 2.0
                cy = rect_y + rect_h / 2.0
                cr.translate(cx, cy)
                cr.rotate(math.radians(rot))
                cr.translate(-cx, -cy)

            cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, 0.95)
            cr.set_line_width((2.5 if is_image else 2.0) / self.zoom_level)
            if is_image:
                cr.set_dash([4.0 / self.zoom_level, 4.0 / self.zoom_level])

            radius = min(5.0 / self.zoom_level, rect_w / 2.0, rect_h / 2.0)
            cr.new_sub_path()
            cr.arc(rect_x + radius, rect_y + radius, radius, math.pi, 1.5 * math.pi)
            cr.arc(rect_x + rect_w - radius, rect_y + radius, radius, 1.5 * math.pi, 2.0 * math.pi)
            cr.arc(rect_x + rect_w - radius, rect_y + rect_h - radius, radius, 0, 0.5 * math.pi)
            cr.arc(rect_x + radius, rect_y + rect_h - radius, radius, 0.5 * math.pi, math.pi)
            cr.close_path()
            cr.stroke()

            if not isinstance(selected_obj, TableSelection):
                # Stalk rotation handle
                stalk_len = 22.0 / self.zoom_level
                stalk_x = rect_x + rect_w / 2.0
                stalk_base_y = rect_y
                stalk_tip_y = rect_y - stalk_len
                rot_handle_r = 5.0 / self.zoom_level

                cr.save()
                cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, 0.9)
                cr.set_line_width(1.5 / self.zoom_level)
                cr.set_dash([])
                cr.move_to(stalk_x, stalk_base_y)
                cr.line_to(stalk_x, stalk_tip_y)
                cr.stroke()

                cr.arc(stalk_x, stalk_tip_y, rot_handle_r, 0, 2 * math.pi)
                cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
                cr.fill_preserve()
                cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, 1.0)
                cr.set_line_width(1.5 / self.zoom_level)
                cr.stroke()
                cr.restore()

            if not editing_text:
                handle_size = 8.0 / self.zoom_level
                handle_color_rgba = rgba
                
                handles = [
                    ("nw", rect_x, rect_y),                                   # top-left
                    ("ne", rect_x + rect_w, rect_y),                          # top-right
                    ("sw", rect_x, rect_y + rect_h),                          # bottom-left
                    ("se", rect_x + rect_w, rect_y + rect_h),                 # bottom-right
                    ("n", rect_x + rect_w / 2.0, rect_y),                     # top
                    ("s", rect_x + rect_w / 2.0, rect_y + rect_h),            # bottom
                    ("w", rect_x, rect_y + rect_h / 2.0),                     # left
                    ("e", rect_x + rect_w, rect_y + rect_h / 2.0),            # right
                ]
                
                if isinstance(selected_obj, EditableText):
                    handles = handles[:4]
                for handle_name, handle_x, handle_y in handles:
                    cr.set_source_rgba(handle_color_rgba.red, handle_color_rgba.green, handle_color_rgba.blue, 1.0)
                    cr.rectangle(handle_x - handle_size / 2.0, handle_y - handle_size / 2.0, handle_size, handle_size)
                    cr.fill()
                    cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
                    cr.rectangle(handle_x - handle_size / 2.0, handle_y - handle_size / 2.0, handle_size, handle_size)
                    cr.set_line_width(1.0 / self.zoom_level)
                    cr.stroke()
            cr.restore()

        cr.restore()

        if self.view_mode and self.view_sel_rect:
            cr.save()
            cr.set_source_rgba(0.12,0.47,0.9,0.28)
            quads=getattr(self._active_session,'view_selection_quads',[])
            if quads:
                for quad in quads:
                    points=(quad.ul,quad.ur,quad.lr,quad.ll)
                    cr.move_to(page_offset_x+points[0].x*self.zoom_level,page_offset_y+points[0].y*self.zoom_level)
                    for point in points[1:]:
                        cr.line_to(page_offset_x+point.x*self.zoom_level,page_offset_y+point.y*self.zoom_level)
                    cr.close_path()
            else:
                x0,y0,x1,y1=self.view_sel_rect
                cr.rectangle(page_offset_x+x0*self.zoom_level,page_offset_y+y0*self.zoom_level,
                             (x1-x0)*self.zoom_level,(y1-y0)*self.zoom_level)
            cr.fill()
            cr.restore()

        if self._search_document is self.doc:
            page = self.doc[self.current_page_index]
            for result_index, (result_page, rect) in enumerate(self.search_results):
                if result_page != self.current_page_index:
                    continue
                visual_rect = rect * page.rotation_matrix
                cr.save()
                cr.set_source_rgba(1.0, 0.72, 0.12, 0.48 if result_index == self.search_current_result else 0.27)
                cr.rectangle(page_offset_x + visual_rect.x0 * self.zoom_level,
                             page_offset_y + visual_rect.y0 * self.zoom_level,
                             visual_rect.width * self.zoom_level,
                             visual_rect.height * self.zoom_level)
                cr.fill()
                cr.restore()

    def _visual_to_unrotated_page_coords(self, vis_x, vis_y):
        """Convert visual page coordinates to unrotated PDF cropbox coordinates."""
        if not self.doc or not (0 <= self.current_page_index < len(self.doc)):
            return vis_x, vis_y
        page = self.doc[self.current_page_index]
        if (page.rotation % 360) == 0:
            return vis_x, vis_y
        p = fitz.Point(vis_x, vis_y) * (~page.rotation_matrix)
        return p.x, p.y

    def _unrotated_to_visual_page_coords(self, unrot_x, unrot_y):
        """Convert unrotated PDF cropbox coordinates to visual page coordinates."""
        if not self.doc or not (0 <= self.current_page_index < len(self.doc)):
            return unrot_x, unrot_y
        page = self.doc[self.current_page_index]
        if (page.rotation % 360) == 0:
            return unrot_x, unrot_y
        p = fitz.Point(unrot_x, unrot_y) * page.rotation_matrix
        return p.x, p.y

    def _visual_to_unrotated_delta(self, dx, dy):
        """Convert a visual delta vector to an unrotated page delta vector."""
        if not self.doc or not (0 <= self.current_page_index < len(self.doc)):
            return dx, dy
        page = self.doc[self.current_page_index]
        if (page.rotation % 360) == 0:
            return dx, dy
        inv_mat = ~page.rotation_matrix
        p0 = fitz.Point(0, 0) * inv_mat
        p1 = fitz.Point(dx, dy) * inv_mat
        return p1.x - p0.x, p1.y - p0.y

    def _find_text_at_pos(self, page_x, page_y):
        """Find text at pos."""
        try:
            coords = self._visual_to_unrotated_page_coords(page_x, page_y)
            if isinstance(coords, (tuple, list)) and len(coords) == 2:
                page_x, page_y = coords
        except Exception:
            pass
        for text_obj in reversed(self.editable_texts):
            if getattr(text_obj, 'page_number', self.current_page_index) != self.current_page_index:
                continue
            if not text_obj.bbox: continue
            x1, y1, x2, y2 = text_obj.bbox
            rot = getattr(text_obj, 'rotation', 0.0) % 360.0
            px, py = page_x, page_y
            if rot != 0.0:
                cx = (x1 + x2) / 2.0
                cy = (y1 + y2) / 2.0
                px, py = pdf_handler.rotate_point(page_x, page_y, cx, cy, -rot)
            tolerance = 2 / self.zoom_level
            if (x1 - tolerance) <= px <= (x2 + tolerance) and \
               (y1 - tolerance) <= py <= (y2 + tolerance):
                return text_obj
        return None

    def _find_image_at_pos(self, page_x, page_y):
        """Find image at pos."""
        try:
            coords = self._visual_to_unrotated_page_coords(page_x, page_y)
            if isinstance(coords, (tuple, list)) and len(coords) == 2:
                page_x, page_y = coords
        except Exception:
            pass
        for img_obj in reversed(self.editable_images):
            if getattr(img_obj, 'page_number', self.current_page_index) != self.current_page_index:
                continue
            if not img_obj.bbox: continue
            x1, y1, x2, y2 = img_obj.bbox
            rot = getattr(img_obj, 'rotation', 0.0) % 360.0
            px, py = page_x, page_y
            if rot != 0.0:
                cx = (x1 + x2) / 2.0
                cy = (y1 + y2) / 2.0
                px, py = pdf_handler.rotate_point(page_x, page_y, cx, cy, -rot)
            if x1 <= px <= x2 and y1 <= py <= y2:
                return img_obj
        return None

    def _find_shape_at_pos(self, page_x, page_y):
        """Find shape at pos."""
        try:
            coords = self._visual_to_unrotated_page_coords(page_x, page_y)
            if isinstance(coords, (tuple, list)) and len(coords) == 2:
                page_x, page_y = coords
        except Exception:
            pass
        for shape_obj in reversed(self.editable_shapes):
            if shape_obj.page_number != self.current_page_index:
                continue
            if not shape_obj.bbox: 
                continue
            x1, y1, x2, y2 = shape_obj.bbox
            rot = getattr(shape_obj, 'rotation', 0.0) % 360.0
            px, py = page_x, page_y
            if rot != 0.0:
                cx = (x1 + x2) / 2.0
                cy = (y1 + y2) / 2.0
                px, py = pdf_handler.rotate_point(page_x, page_y, cx, cy, -rot)
            tolerance = 3 / self.zoom_level
            if (x1 - tolerance) <= px <= (x2 + tolerance) and \
               (y1 - tolerance) <= py <= (y2 + tolerance):
                return shape_obj
        return None

    def _find_stroke_at_pos(self, page_x, page_y):
        """Find stroke at pos."""
        try:
            coords = self._visual_to_unrotated_page_coords(page_x, page_y)
            if isinstance(coords, (tuple, list)) and len(coords) == 2:
                page_x, page_y = coords
        except Exception:
            pass
        for stroke in reversed(getattr(self, 'editable_strokes', [])):
            if stroke.page_number != self.current_page_index:
                continue
            if not stroke.bbox:
                continue
            x1, y1, x2, y2 = stroke.bbox
            rot = getattr(stroke, 'rotation', 0.0) % 360.0
            px, py = page_x, page_y
            if rot != 0.0:
                cx = (x1 + x2) / 2.0
                cy = (y1 + y2) / 2.0
                px, py = pdf_handler.rotate_point(page_x, page_y, cx, cy, -rot)
            tolerance = max(stroke.stroke_width, 8.0) / self.zoom_level
            if (x1 - tolerance) <= px <= (x2 + tolerance) and \
               (y1 - tolerance) <= py <= (y2 + tolerance):
                return stroke
        return None

    def _find_table_at_pos(self, page_x, page_y):
        obj = (self._find_image_at_pos(page_x, page_y) or self._find_text_at_pos(page_x, page_y)
               or self._find_shape_at_pos(page_x, page_y))
        table_id = getattr(obj, 'table_id', None)
        if not table_id:
            return None
        members = [item for item in self.editable_shapes + self.editable_texts
                   if getattr(item, 'table_id', None) == table_id
                   and item.page_number == self.current_page_index]
        if any(isinstance(item, EditableShape) for item in members):
            return TableSelection(members)
        return None

    def _accent_rgba(self, area):
        found, rgba = area.get_style_context().lookup_color("accent_color")
        if not found:
            rgba = Gdk.RGBA()
            rgba.parse("#3584e4")
        return rgba

    def _object_at_pos(self, page_x, page_y):
        """The topmost editable object under a visual page point, as a click picks it."""
        return (self._find_image_at_pos(page_x, page_y) or self._find_text_at_pos(page_x, page_y)
                or self._find_shape_at_pos(page_x, page_y) or self._find_stroke_at_pos(page_x, page_y))

    def _find_resize_handle_at_pos(self, drawn_x, drawn_y, selected_obj):
        """Find resize handle or rotation stalk handle at pos."""
        if not selected_obj or not selected_obj.bbox:
            return None
        
        x1, y1, x2, y2 = selected_obj.bbox
        page_offset_x = max(0, (self.pdf_view.get_allocated_width() - self.current_pdf_page_width) / 2)
        page_offset_y = max(0, (self.pdf_view.get_allocated_height() - self.current_pdf_page_height) / 2)
        
        vis_x = (drawn_x - page_offset_x) / self.zoom_level
        vis_y = (drawn_y - page_offset_y) / self.zoom_level
        unrot_x, unrot_y = vis_x, vis_y
        try:
            coords = self._visual_to_unrotated_page_coords(vis_x, vis_y)
            if isinstance(coords, (tuple, list)) and len(coords) == 2:
                unrot_x, unrot_y = coords
        except Exception:
            pass

        padding = 3.0 / self.zoom_level
        rect_x = x1 - padding
        rect_y = y1 - padding
        rect_w = (x2 - x1) + (2 * padding)
        rect_h = (y2 - y1) + (2 * padding)

        rot = getattr(selected_obj, 'rotation', 0.0) % 360.0
        cx = rect_x + rect_w / 2.0
        cy = rect_y + rect_h / 2.0

        if rot != 0.0:
            px, py = pdf_handler.rotate_point(unrot_x, unrot_y, cx, cy, -rot)
        else:
            px, py = unrot_x, unrot_y

        stalk_len = 22.0 / self.zoom_level
        rot_hx = cx
        rot_hy = rect_y - stalk_len
        rot_tolerance = 8.0 / self.zoom_level
        if not isinstance(selected_obj, TableSelection) and math.hypot(px - rot_hx, py - rot_hy) <= rot_tolerance:
            return "rotate"
        
        if isinstance(selected_obj, EditableText) and self.inline_editor_widget is not None:
            return None
        
        handle_size = 8.0 / self.zoom_level
        handle_tolerance = (4.0 if getattr(self, 'tool_mode', None) in ("pen", "highlighter") else 4.5) / self.zoom_level
        
        handles = [
            ("nw", rect_x, rect_y),
            ("ne", rect_x + rect_w, rect_y),
            ("sw", rect_x, rect_y + rect_h),
            ("se", rect_x + rect_w, rect_y + rect_h),
            ("n", rect_x + rect_w / 2.0, rect_y),
            ("s", rect_x + rect_w / 2.0, rect_y + rect_h),
            ("w", rect_x, rect_y + rect_h / 2.0),
            ("e", rect_x + rect_w, rect_y + rect_h / 2.0),
        ]
        
        if isinstance(selected_obj, EditableText):
            handles = handles[:4]
        for handle_name, handle_x, handle_y in handles:
            if abs(px - handle_x) <= handle_tolerance and abs(py - handle_y) <= handle_tolerance:
                return handle_name
        
        return None

    def _page_point_at(self, x, y):
        """Page position under window coordinates, or None outside the visible page."""
        if self._at_home or not self.doc or not self.pdf_view.get_mapped():
            return None
        ok, area = self.pdf_scroll.compute_bounds(self)
        found, point = self.compute_point(self.pdf_view, Graphene.Point().init(x, y))
        if not ok or not found or not area.contains_point(Graphene.Point().init(x, y)):
            return None
        left = max(0, (self.pdf_view.get_width() - self.current_pdf_page_width) / 2)
        top = max(0, (self.pdf_view.get_height() - self.current_pdf_page_height) / 2)
        if not (0 <= point.x - left <= self.current_pdf_page_width
                and 0 <= point.y - top <= self.current_pdf_page_height):
            return None
        return (point.x - left) / self.zoom_level, (point.y - top) / self.zoom_level

    def _set_zoom(self, new_zoom, focal_point=None, preserve_fit=False, to_top=False):
        """Set zoom level smoothly with focal point anchoring, without reloading page."""
        if not self.doc or not (0 <= self.current_page_index < pdf_handler.get_page_count(self.doc)):
            return

        if not preserve_fit:
            self._active_session.fit_to_view = False
            self._active_session.fit_on_load = False
        clamped_zoom = max(0.1, min(8.0, new_zoom))
        if abs(clamped_zoom - self.zoom_level) < 0.001:
            return

        if self.continuous_view.enabled:
            self.continuous_view.zoom(clamped_zoom,focal_point)
            return
        old_zoom = self.zoom_level
        self.zoom_level = clamped_zoom
        self.zoom_label.set_text(f"{round(self.zoom_level * 100)}%")

        page = self.doc.load_page(self.current_page_index)
        new_page_w = int(page.rect.width * self.zoom_level)
        new_page_h = int(page.rect.height * self.zoom_level)

        h_adj = self.pdf_scroll.get_hadjustment()
        v_adj = self.pdf_scroll.get_vadjustment()

        # Viewport dimensions
        vp_w = h_adj.get_page_size() if h_adj and h_adj.get_page_size() > 0 else float(self.pdf_scroll.get_allocated_width())
        vp_h = v_adj.get_page_size() if v_adj and v_adj.get_page_size() > 0 else float(self.pdf_scroll.get_allocated_height())

        scroll_x = h_adj.get_value() if h_adj else 0.0
        scroll_y = v_adj.get_value() if v_adj else 0.0

        # Current allocated drawing area dimensions
        da_w = max(self.pdf_view.get_allocated_width(), self.current_pdf_page_width)
        da_h = max(self.pdf_view.get_allocated_height(), self.current_pdf_page_height)
        page_offset_x = max(0.0, (da_w - self.current_pdf_page_width) / 2.0)
        page_offset_y = max(0.0, (da_h - self.current_pdf_page_height) / 2.0)

        # Determine focal anchor on the PDF page and screen viewport
        if focal_point is not None:
            focus_x, focus_y = focal_point
            doc_x = (focus_x - page_offset_x) / old_zoom
            doc_y = (focus_y - page_offset_y) / old_zoom
            vp_x = focus_x - scroll_x
            vp_y = focus_y - scroll_y
        else:
            center_x = scroll_x + (vp_w / 2.0)
            center_y = scroll_y + (vp_h / 2.0)
            doc_x = (center_x - page_offset_x) / old_zoom
            doc_y = (center_y - page_offset_y) / old_zoom
            vp_x = vp_w / 2.0
            vp_y = vp_h / 2.0

        # Update content dimensions
        self.current_pdf_page_width = new_page_w
        self.current_pdf_page_height = new_page_h
        self.pdf_view.set_content_width(new_page_w)
        self.pdf_view.set_content_height(new_page_h)

        # Reposition active inline editor if open
        self._update_inline_editor_position()

        # Calculate new offsets for new page size vs viewport
        new_da_w = max(new_page_w, int(vp_w))
        new_da_h = max(new_page_h, int(vp_h))
        new_offset_x = max(0.0, (new_da_w - new_page_w) / 2.0)
        new_offset_y = max(0.0, (new_da_h - new_page_h) / 2.0)

        new_focus_x = new_offset_x + (doc_x * self.zoom_level)
        new_focus_y = new_offset_y + (doc_y * self.zoom_level)

        new_scroll_x = new_focus_x - vp_x
        new_scroll_y = new_focus_y - vp_y
        if to_top:
            new_scroll_x = new_scroll_y = 0

        def _apply_scroll():
            if h_adj:
                max_x = max(0.0, h_adj.get_upper() - h_adj.get_page_size())
                h_adj.set_value(max(0.0, min(new_scroll_x, max_x)))
            if v_adj:
                max_y = max(0.0, v_adj.get_upper() - v_adj.get_page_size())
                v_adj.set_value(max(0.0, min(new_scroll_y, max_y)))
            return False

        _apply_scroll()
        GLib.idle_add(_apply_scroll)

        self.pdf_view.queue_draw()

    def _on_fit_canvas_resize(self,widget,width,height):
        session=self._active_session
        if session and session.doc and session.fit_to_view:
            viewport=(self.pdf_scroll.get_width(),self.pdf_scroll.get_height())
            if viewport!=getattr(session,'_fit_viewport',None):
                self._schedule_fit_document(session)

    def _schedule_fit_document(self,session):
        """Fit the page to the canvas once the canvas has its allocation."""
        if getattr(self,'_fit_session',None) is session:
            return
        self._fit_session=session
        allocations=0
        def fit_after_layout():
            nonlocal allocations
            if self._active_session is not session or not session.doc or session.doc.is_closed or not session.fit_to_view:
                if self._fit_session is session:
                    self._fit_session=None
                return GLib.SOURCE_REMOVE
            width=self.pdf_scroll.get_width()
            height=self.pdf_scroll.get_height()
            if not self.pdf_scroll.get_mapped() or width<=32 or height<=32:
                return GLib.SOURCE_CONTINUE
            allocations+=1
            if allocations<2:
                return GLib.SOURCE_CONTINUE
            zoom=navigation.fit_zoom(session,width,height)
            session._fit_viewport=(width,height)
            # Resizing the window keeps the reading position when fitted to the width.
            to_top=session.fit_on_load or session.fit_mode!='width'
            self._set_zoom(zoom,preserve_fit=True,to_top=to_top)
            session.fit_on_load=False
            if self._fit_session is session:
                self._fit_session=None
            if not to_top:
                return GLib.SOURCE_REMOVE
            self.pdf_scroll.get_hadjustment().set_value(0)
            if self.continuous_view.enabled:
                self.continuous_view.goto(session.current_page_index)
            else:
                self.pdf_scroll.get_vadjustment().set_value(0)
            return GLib.SOURCE_REMOVE
        GLib.timeout_add(30,fit_after_layout)

    def on_zoom_in(self, button=None, focal_point=None):
        if not self.doc: return
        self._set_zoom(self.zoom_level * 1.2, focal_point=focal_point)

    def on_zoom_out(self, button=None, focal_point=None):
        if not self.doc: return
        self._set_zoom(self.zoom_level / 1.2, focal_point=focal_point)

    def on_scroll_zoom(self, controller, dx, dy):
        """Scroll within a page, turn at its edge, or zoom with Ctrl+wheel."""
        if not self.doc or not dy:
            return False
        if controller.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            # Small touchpad deltas give small zoom changes; wheel notches give 20%.
            delta=dy
            if hasattr(controller,'get_unit') and controller.get_unit()==Gdk.ScrollUnit.SURFACE:
                delta=dy/100
            self._set_zoom(self.zoom_level * 1.2 ** max(-4,min(4,-delta)),
                           focal_point=getattr(self, '_last_pointer_pos', None))
            return True
        if abs(dx)>abs(dy):
            return False
        if self.continuous_view.enabled:
            return False
        adjustment=self.pdf_scroll.get_vadjustment()
        bottom=max(adjustment.get_lower(),adjustment.get_upper()-adjustment.get_page_size())
        at_edge=(dy>0 and adjustment.get_value()>=bottom-1) or (
            dy<0 and adjustment.get_value()<=adjustment.get_lower()+1)
        if not at_edge:
            self._page_scroll_delta=0
            return False  # GtkScrolledWindow provides smooth scrolling within the page.
        now=GLib.get_monotonic_time()
        direction=1 if dy>0 else -1
        previous=getattr(self,'_page_scroll_direction',0)
        if direction!=previous or now-getattr(self,'_page_scroll_time',0)>350000:
            self._page_scroll_delta=0
        self._page_scroll_direction=direction
        self._page_scroll_time=now
        self._page_scroll_delta=getattr(self,'_page_scroll_delta',0)+dy
        if abs(self._page_scroll_delta)<1:
            return True
        if direction==previous and now-getattr(self,'_last_page_scroll_turn',0)<180000:
            self._page_scroll_delta=0
            return True
        target=self.current_page_index+direction
        self._page_scroll_delta=0
        if not 0<=target<self.doc.page_count:
            return True
        self._last_page_scroll_turn=now
        source=self.doc
        self._apply_and_hide_editor()
        self._load_page(target)
        def position_page():
            if self.doc is source and self.current_page_index==target:
                adjustment=self.pdf_scroll.get_vadjustment()
                value=adjustment.get_lower() if direction>0 else max(
                    adjustment.get_lower(),adjustment.get_upper()-adjustment.get_page_size())
                adjustment.set_value(value)
            return GLib.SOURCE_REMOVE
        GLib.timeout_add(60,position_page)
        return True

    def _toggle_fullscreen(self):
        """Show just the document, keeping the normal layout intact for return."""
        if getattr(self,'_document_only_view',False):
            self._exit_document_view()
            return
        if not self.doc:
            if self.is_fullscreen():
                self.unfullscreen()
            else:
                self.fullscreen()
            return
        self._apply_and_hide_editor()
        self.document_tools.close_note_bubble()
        self._document_view_parent=self.pdf_scroll.get_parent()
        self._document_view_previous=self.pdf_scroll.get_prev_sibling()
        if isinstance(self._document_view_parent,Gtk.Overlay):
            self._document_view_parent.set_child(None)
        else:self._document_view_parent.remove(self.pdf_scroll)
        self.document_only_box.append(self.pdf_scroll)
        self._document_only_view=True
        self.document_view_stack.set_visible_child_name('document')
        self.fullscreen()
        self.pdf_view.grab_focus()

    def _exit_document_view(self,unfullscreen=True):
        if getattr(self,'_document_only_view',False):
            self._document_only_view=False
            self.document_only_box.remove(self.pdf_scroll)
            if isinstance(self._document_view_parent,Gtk.Overlay):
                self._document_view_parent.set_child(self.pdf_scroll)
            else:self._document_view_parent.insert_child_after(self.pdf_scroll,self._document_view_previous)
            self.document_view_stack.set_visible_child_name('normal')
            self.pdf_view.grab_focus()
        if unfullscreen:
            self.unfullscreen()

    def _on_reader_fullscreen_changed(self,window,param):
        if not self.is_fullscreen() and getattr(self,'_document_only_view',False):
            self._exit_document_view(unfullscreen=False)

    def _on_zoom_slider_changed(self, scale):
        """Zoom the document as the status bar slider moves."""
        if getattr(self, '_updating_zoom_slider', False) or not self.doc:
            return
        value = scale.get_value()
        if abs(value) < 0.05:
            value = 0.0  # snap to 100%
        self._set_zoom(2 ** value)

    def _sync_zoom_slider(self, label, pspec=None):
        """Follow every zoom change (buttons, wheel, fit) with the slider."""
        if not hasattr(self, 'zoom_slider'):
            return
        try:
            zoom = float(label.get_text().rstrip('%')) / 100.0
        except ValueError:
            return
        if zoom <= 0:
            return
        value = math.log2(zoom)
        # The label is rounded to whole percents: ignore that rounding while dragging.
        if abs(value - self.zoom_slider.get_value()) < 0.02:
            return
        self._updating_zoom_slider = True
        self.zoom_slider.set_value(value)
        self._updating_zoom_slider = False
