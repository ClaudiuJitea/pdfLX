"""Per-file reading position, recent-file thumbnails, and crash recovery.

Recovery copies of modified, unencrypted documents are written periodically to
``$XDG_STATE_HOME/pdflx/recovery`` and removed when the document is saved or
closed normally. Whatever is left over at start-up is offered for recovery.
"""
import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path

from gi.repository import GLib

from . import paths
from .i18n import get_setting, set_setting

logger = logging.getLogger(__name__)

POSITIONS_KEY = 'file_positions'
MAX_POSITIONS = 200
AUTOSAVE_MINUTES = 2
MAX_THUMBNAILS = 60


def _cache_dir():
    return paths.ensure_private(paths.cache_dir() / 'thumbnails')


def _key(path):
    return os.path.abspath(os.path.normpath(str(path)))


# ---------------------------------------------------------------- reading position

def remember_position(path, page, zoom=None, scroll_mode=None, fit=None):
    """Store where reading stopped. ``fit`` is 'width', 'page', or '' for a fixed zoom."""
    if not path:
        return
    positions = get_setting(POSITIONS_KEY, {}) or {}
    if not isinstance(positions, dict):
        positions = {}
    key = _key(path)
    positions.pop(key, None)
    positions[key] = {'page': int(page), 'zoom': float(zoom) if zoom else None, 'mode': scroll_mode,
                      'fit': fit, 'time': int(time.time())}
    if len(positions) > MAX_POSITIONS:
        for old in sorted(positions, key=lambda k: positions[k].get('time', 0))[:len(positions) - MAX_POSITIONS]:
            positions.pop(old, None)
    set_setting(POSITIONS_KEY, positions)


def recall_position(path):
    if not path:
        return None
    positions = get_setting(POSITIONS_KEY, {}) or {}
    return positions.get(_key(path)) if isinstance(positions, dict) else None


def forget_positions():
    set_setting(POSITIONS_KEY, {})


# ---------------------------------------------------------------- thumbnails

def thumbnail_path(path):
    digest = hashlib.sha1(_key(path).encode('utf-8')).hexdigest()
    return _cache_dir() / f'{digest}.png'


def store_thumbnail(doc, path, width=96):
    """Cache a first-page thumbnail for the recent-files list (not for encrypted files)."""
    try:
        if not path or getattr(doc, 'needs_pass', False) or doc.is_encrypted or not doc.page_count:
            return
        import pymupdf as fitz
        page = doc[0]
        scale = width / max(1, page.rect.width)
        page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, annots=True).save(str(thumbnail_path(path)))
        prune_thumbnails()
    except Exception as error:
        logger.debug('Thumbnail cache failed for %s: %s', path, error)


def prune_thumbnails(limit=MAX_THUMBNAILS):
    """Keep the previews of the recent files and the newest of the others."""
    recents = get_setting('recent_opened_files', [])
    listed = {thumbnail_path(p) for p in recents if isinstance(p, str)} if isinstance(recents, list) else set()
    files = []
    for entry in _cache_dir().glob('*.png'):
        if entry in listed:
            continue
        try:
            files.append((entry.stat().st_mtime, entry))
        except OSError:
            continue
    for _modified, entry in sorted(files, key=lambda item: item[0], reverse=True)[limit:]:
        entry.unlink(missing_ok=True)


def forget_thumbnails(files=None):
    """Remove the cached previews of ``files``, or every preview."""
    if files is None:
        prune_thumbnails(0)
        return
    for path in files:
        thumbnail_path(path).unlink(missing_ok=True)


def cached_thumbnail(path):
    candidate = thumbnail_path(path)
    try:
        if candidate.is_file() and candidate.stat().st_mtime >= os.path.getmtime(path) - 1:
            return str(candidate)
    except OSError:
        pass
    return None


# ---------------------------------------------------------------- recovery

def recovery_dir():
    return paths.ensure_private(paths.state_dir() / 'recovery')


def pending_recoveries():
    """Recovery entries left by a previous run: list of dicts with path/meta."""
    entries = []
    for meta_path in sorted(recovery_dir().glob('*.json')):
        pdf = meta_path.with_suffix('.pdf')
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            meta = {}
        if pdf.is_file() and meta.get('pid') != os.getpid():
            meta['recovery_file'] = str(pdf)
            meta['meta_file'] = str(meta_path)
            entries.append(meta)
        elif not pdf.is_file():
            meta_path.unlink(missing_ok=True)
    return entries


def discard_recovery(entry):
    for key in ('recovery_file', 'meta_file'):
        try:
            Path(entry[key]).unlink(missing_ok=True)
        except (OSError, KeyError):
            pass


class RecoveryManager:
    """Periodically snapshot modified sessions so work survives a crash."""

    def __init__(self, window):
        self.window = window
        self.enabled = False
        self.source = None
        self.configure()

    def configure(self):
        """(Re)start the timer from the user's preferences."""
        self.stop()
        self.enabled = bool(get_setting('autosave_recovery', True))
        if not self.enabled:
            for session in list(getattr(self.window, 'sessions', None) or ()):
                self.discard(session)
            return  # nothing is written until the user turns copies on again
        try:
            minutes = max(1, min(60, int(get_setting('autosave_minutes', AUTOSAVE_MINUTES))))
        except (TypeError, ValueError):
            minutes = AUTOSAVE_MINUTES
        self.source = GLib.timeout_add_seconds(minutes * 60, self.tick)

    def _paths(self, session):
        base = recovery_dir() / session.session_id
        return base.with_suffix('.pdf'), base.with_suffix('.json')

    def tick(self):
        for session in list(getattr(self.window, 'sessions', ())):
            try:
                self.snapshot(session)
            except Exception as error:
                logger.warning('Recovery snapshot failed: %s', error)
        return GLib.SOURCE_CONTINUE

    def snapshot(self, session, wait=False):
        """Write a recovery copy; with ``wait``, return whether it reached the disk."""
        doc = session.doc
        if doc is None or not session.is_modified:
            return False
        if doc.is_encrypted or getattr(doc, 'editor_password', ''):
            # Never write decrypted copies of protected documents to disk.
            return False
        from .page_state import persist
        import pymupdf as fitz
        persist(doc)
        data = doc.tobytes(garbage=0, deflate=True, encryption=fitz.PDF_ENCRYPT_KEEP)
        meta = {'original': session.pdf_path, 'title': session.title, 'time': int(time.time()),
                'page': session.current_page_index, 'pid': os.getpid()}
        pdf_path, meta_path = self._paths(session)
        written = threading.Event()

        def write():
            try:
                temporary = pdf_path.with_suffix('.part')
                temporary.write_bytes(data)
                os.replace(temporary, pdf_path)
                meta_path.write_text(json.dumps(meta), encoding='utf-8')
                written.set()
            except OSError as error:
                logger.warning('Could not write recovery copy: %s', error)
        if wait:
            write()
        else:
            threading.Thread(target=write, daemon=True).start()
        return written.is_set()

    def discard(self, session):
        for path in self._paths(session):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def stop(self):
        if self.source:
            GLib.source_remove(self.source)
            self.source = None
