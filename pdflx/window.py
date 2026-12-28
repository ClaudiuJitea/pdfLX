"""The main window. Its behaviour lives in the window_*.py modules, one mixin per topic."""
import logging
import os

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import constants, desktop, session_memory, theme, utils
from .i18n import _
from .models import DocumentSession, PdfPage
from .undo_manager import UndoManager
from .window_actions import ActionsMixin
from .window_canvas import CanvasMixin
from .window_commands import CommandsMixin
from .window_drag import DragMixin
from .window_export import ExportMixin
from .window_files import FilesMixin
from .window_highlight import HighlightMixin
from .window_layout import LayoutMixin
from .window_objects import ObjectsMixin
from .window_pages import PagesMixin
from .window_pointer import PointerMixin
from .window_tabs import TabsMixin
from .window_text import TextMixin
from .window_toolbars import ToolbarsMixin

logger = logging.getLogger(__name__)


class PdfEditorWindow(TabsMixin, LayoutMixin, ToolbarsMixin, ActionsMixin, FilesMixin,
                      ExportMixin, PagesMixin, CanvasMixin, ObjectsMixin, TextMixin,
                      PointerMixin, DragMixin, CommandsMixin, HighlightMixin,
                      Adw.ApplicationWindow):
    """Main application window providing PDF viewing, editing, annotation, and exporting capabilities."""
    _active_session = None
    sessions = None
    tab_view = None
    tab_bar = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.set_title(constants.APP_NAME)
        self.set_default_size(1200, 800)
        self.set_icon_name(constants.APP_ICON)
        try:
            display = Gdk.Display.get_default()
            if display:
                icon_theme = Gtk.IconTheme.get_for_display(display)
                icons_dir = os.path.join(os.path.dirname(__file__), "icons")
                if os.path.exists(icons_dir) and icons_dir not in icon_theme.get_search_path():
                    icon_theme.add_search_path(icons_dir)
                img_dir = os.path.join(os.path.dirname(__file__), "img")
                if os.path.exists(img_dir) and img_dir not in icon_theme.get_search_path():
                    icon_theme.add_search_path(img_dir)
        except Exception:
            pass

        self.sessions = []
        self._active_session = DocumentSession(undo_manager=UndoManager(self))
        self.sessions.append(self._active_session)
        self.tab_view = None
        self.tab_bar = None
        self._is_switching_tabs = False
        self._at_home = False
        self._closing = False
        self._close_declined = set()
        self.logout_guard = desktop.LogoutGuard(self)

        self.current_file_path = None
        self.original_file_path = None
        self.allow_incremental_save = True
        self.doc = None 
        self.current_page_index = 0
        self.zoom_level = 1.0
        self.search_results = []
        self.search_current_result = -1
        self._search_generation = 0
        self._search_document = None
        self._search_resetting = False
        self._last_pointer_pos = None
        self.pages_model = Gio.ListStore(item_type=PdfPage)
        self.editable_texts = [] 
        self.editable_images = []
        self.editable_shapes = []
        self.editable_strokes = []
        self.selected_text = None
        self.selected_image = None
        self.selected_shape = None
        self.selected_table = None
        self.table_drag_state = None
        self.table_drag_table = None
        self._selection_box = None
        self.selected_stroke = None
        self.text_edit_popover = None
        self.text_edit_view = None
        self.remembers_tabs = desktop.is_real_app(self)
        self.dragged_object = None
        self.drag_start_pos = (0, 0)
        self.drag_object_start_pos = (0, 0)
        self.resize_handle = None  
        self.resize_start_bbox = None  
        self.dragging_to_create = False  
        self.temp_shape = None  
        self.temp_stroke = None
        self.temp_image_bbox = None  
        self._pending_signature = None
        self.temp_image_path = None  
        self.drag_start_page_pos = None  
        self.next_shape_fill = (255, 255, 255)
        self.next_shape_stroke = (0, 0, 0)
        self.next_shape_stroke_width = 2.0
        self.next_shape_transparent = True
        self.pen_color = (0.0, 0.0, 0.0)
        self.pen_width = 2.0
        self.highlighter_color = (1.0, 0.9, 0.0)
        self.highlighter_width = 14.0
        self.highlighter_opacity = 0.35
        self.document_modified = False 
        self.tool_mode = "select" 
        self._pan_start = None
        self.current_pdf_page_width = 0
        self.current_pdf_page_height = 0
        self.bold_button = None
        self.italic_button = None
        self.font_scan_in_progress = True
        self.undo_manager = UndoManager(self)
        self.pending_format_change_obj = None
        self.before_format_change_state = None
        self.is_repaired_file = False
        self._last_font_family = None
        self._last_font_size = 11.0
        self._last_is_bold = False
        self._last_is_italic = False
        self._last_is_strikethrough = False
        self._last_alignment = 'left'
        self._last_color = (0.0, 0.0, 0.0)

        self.view_mode = True
        self.view_sel_start = None
        self.view_sel_rect = None
        self.view_selected_text = ""
        self.view_drag_active = False
        
        self.selected_word = None
        self.selected_word_start_char = None
        self.selected_word_end_char = None
        self.word_selection_mode = False

        self.inline_editor_widget = None
        self.inline_editor_text_obj = None

        theme.install()
        self._build_ui()
        self._setup_controllers()
        self._connect_actions()
        self._recent_files_changed()
        self.recovery = session_memory.RecoveryManager(self)
        if desktop.is_real_app(self):
            GLib.timeout_add(600, self._offer_recovery)
        self._update_ui_state() 

        self.status_label.set_text(_("scan_fonts"))
        utils.scan_system_fonts_async(callback_on_done=self._on_font_scan_complete)

    def do_close_request(self):
        """Prompt to save unsaved changes in all open tabs before closing the window."""
        if self._closing:
            return True  # a question from an earlier request is still open
        for session in self.sessions:
            if session.saving:
                self._close_after_save(session, self.close)
                return True
        self._closing = True
        try:
            declined, self._close_declined = self._close_declined, set()
            for session in list(self.sessions):
                if not session.is_modified or session.doc is None or session.session_id in declined:
                    continue

                def resume(answered=declined):
                    self._close_declined = answered
                    self.close()
                if not self._may_discard(session, resume):
                    return True
                declined.add(session.session_id)
            if desktop.is_real_app(self):
                desktop.remember_window(self)
            self._store_open_tabs()
            self.recovery.stop()
            for session in list(self.sessions):
                self.remove_session(session)
            self.logout_guard.sync()
        finally:
            self._closing = False
        return False
