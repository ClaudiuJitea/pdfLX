"""Start screen: the main entry points and the recently opened files."""
import datetime
import random
from pathlib import Path

from gi.repository import Adw, GLib, Gtk, Pango

from . import constants
from .i18n import _
from .session_memory import cached_thumbnail

MAX_ROWS = 10


class WelcomeView(Adw.Bin):
    """The start screen view showing quick actions, recent files, and a tip."""

    def __init__(self, parent_window, **kwargs):
        super().__init__(**kwargs)
        self.parent_window = parent_window
        self._build_ui()
        self.refresh_recent_files()

    def _build_ui(self):
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=32, valign=Gtk.Align.CENTER,
                          margin_top=36, margin_bottom=36, margin_start=24, margin_end=24)
        content.append(self._build_header())
        content.append(self._build_actions())
        content.append(self._build_recent())

        tips = _("tips")
        tip = Gtk.Label(label=random.choice(tips) if isinstance(tips, list) else str(tips),
                        wrap=True, justify=Gtk.Justification.CENTER)
        tip.add_css_class("dim-label")
        tip.add_css_class("caption")
        content.append(tip)

        clamp = Adw.Clamp(maximum_size=680, tightening_threshold=480, child=content)
        self.set_child(Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=clamp))

    def _build_header(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, halign=Gtk.Align.CENTER)
        box.append(Gtk.Image(icon_name=constants.APP_ICON, pixel_size=64, margin_bottom=8))
        title = Gtk.Label(label=constants.APP_NAME)
        title.add_css_class("title-1")
        box.append(title)
        subtitle = Gtk.Label(label=_("app_subtitle"))
        subtitle.add_css_class("dim-label")
        box.append(subtitle)
        return box

    def _build_actions(self):
        box = Gtk.Box(spacing=12, homogeneous=True)
        for label, icon, action, shortcut in (
                (_("btn_open"), "document-open-symbolic", "win.open", "Ctrl+O"),
                (_("btn_new"), "document-new-symbolic", "win.new", "Ctrl+N"),
                (_("btn_guide"), "help-browser-symbolic", "win.quick_guide", "F1")):
            button = Gtk.Button(action_name=action, tooltip_text=f"{label} ({shortcut})",
                                child=Adw.ButtonContent(icon_name=icon, label=label))
            button.add_css_class("welcome-action")
            if action == "win.open":
                button.add_css_class("suggested-action")
            box.append(button)
        return box

    def _build_recent(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        header = Gtk.Box(spacing=8)
        title = Gtk.Label(label=_("recent_header").replace("<b>", "").replace("</b>", ""), xalign=0, hexpand=True)
        title.add_css_class("heading")
        header.append(title)
        self.clear_recent_btn = Gtk.Button(label=_("recent_clear"), tooltip_text=_("recent_clear_tip"))
        self.clear_recent_btn.add_css_class("flat")
        self.clear_recent_btn.connect("clicked", lambda _button: self.parent_window.clear_recent_files())
        header.append(self.clear_recent_btn)
        box.append(header)

        self.recent_list_box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.recent_list_box.add_css_class("boxed-list")
        self.recent_list_box.connect("row-activated", self._on_recent_row_activated)
        box.append(self.recent_list_box)

        self.empty_recent_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.empty_recent_box.add_css_class("card")
        self.empty_recent_box.add_css_class("recent-empty")
        empty_title = Gtk.Label(label=_("recent_empty_title"))
        empty_title.add_css_class("heading")
        hint = Gtk.Label(label=_("recent_empty_hint"), wrap=True, justify=Gtk.Justification.CENTER)
        hint.add_css_class("dim-label")
        self.empty_recent_box.append(empty_title)
        self.empty_recent_box.append(hint)
        box.append(self.empty_recent_box)
        return box

    def refresh_recent_files(self):
        """Rebuild the list of recently opened files from settings."""
        self.recent_list_box.remove_all()
        recent = self.parent_window.recent_files()[:MAX_ROWS]
        for path in recent:
            self.recent_list_box.append(self._create_recent_file_row(path))
        self.clear_recent_btn.set_visible(bool(recent))
        self.recent_list_box.set_visible(bool(recent))
        self.empty_recent_box.set_visible(not recent)

    @staticmethod
    def _describe(path):
        """Folder, size, and modification date of a file; None when it cannot be reached."""
        try:
            info = path.stat()
        except OSError:
            return None
        folder = str(path.parent)
        home = str(Path.home())
        if folder == home or folder.startswith(home + '/'):
            folder = '~' + folder[len(home):]
        modified = datetime.datetime.fromtimestamp(info.st_mtime).strftime("%b %d, %Y")
        return f"{folder}  ·  {GLib.format_size(info.st_size)}  ·  {modified}"

    def _create_recent_file_row(self, file_path):
        path = Path(file_path)
        description = self._describe(path)
        row = Gtk.ListBoxRow(tooltip_text=file_path, activatable=description is not None)
        row.file_path = file_path
        box = Gtk.Box(spacing=12, margin_start=12, margin_end=6, margin_top=8, margin_bottom=8)

        thumbnail = cached_thumbnail(file_path)
        if thumbnail:
            # First-page preview cached when the file was last opened or saved.
            preview = Gtk.Picture.new_for_filename(thumbnail)
            preview.set_content_fit(Gtk.ContentFit.CONTAIN)
            preview.add_css_class("recent-preview")
            # The cached image is larger than the row; the clamp sets its width.
            preview = Adw.Clamp(maximum_size=30, tightening_threshold=30, child=preview, width_request=30)
        else:
            preview = Gtk.Image(icon_name="x-office-document-symbolic", pixel_size=24, width_request=30)
            preview.add_css_class("dim-label")
        preview.set_valign(Gtk.Align.CENTER)
        box.append(preview)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
        name = Gtk.Label(label=path.name, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE)
        details = Gtk.Label(label=description or _("recent_missing"), xalign=0,
                            ellipsize=Pango.EllipsizeMode.MIDDLE)
        details.add_css_class("dim-label")
        details.add_css_class("caption")
        if description is None:
            name.add_css_class("dim-label")
        text.append(name)
        text.append(details)
        box.append(text)

        remove = Gtk.Button(icon_name="window-close-symbolic", tooltip_text=_("recent_remove_tip"),
                            valign=Gtk.Align.CENTER)
        remove.add_css_class("flat")
        remove.add_css_class("circular")
        remove.connect("clicked", lambda _button: self.parent_window.forget_recent_file(file_path))
        box.append(remove)
        row.set_child(box)
        return row

    def _on_recent_row_activated(self, _list_box, row):
        self.parent_window.open_path(row.file_path)
