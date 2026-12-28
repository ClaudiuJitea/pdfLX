"""Where pdfLX keeps its files, and how it replaces them safely.

Directories follow the XDG Base Directory specification. They hold document
names, page previews and recovery copies, so new ones are private to the user.
"""
import os
import shutil
from pathlib import Path

APP_DIR = 'pdflx'


def _base(variable, *fallback):
    value = os.environ.get(variable, '')
    # The specification says relative values are invalid and must be ignored.
    return Path(value) if os.path.isabs(value) else Path.home().joinpath(*fallback)


def config_dir():
    return _base('XDG_CONFIG_HOME', '.config') / APP_DIR


def legacy_config_dir():
    """Used by pdfLX 0.5.0 and older, which ignored XDG_CONFIG_HOME."""
    return Path.home() / '.config' / APP_DIR


def state_dir():
    return _base('XDG_STATE_HOME', '.local', 'state') / APP_DIR


def cache_dir():
    return _base('XDG_CACHE_HOME', '.cache') / APP_DIR


def ensure_private(path):
    """Create a directory readable only by the user (existing ones are left as they are)."""
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def replace_file(temporary, target):
    """Move a finished temporary file over ``target`` in one step.

    Follows a symbolic link instead of replacing it, and keeps the permissions
    of the file being replaced so a private document stays private.
    """
    target = os.path.realpath(target)
    if os.path.exists(target):
        shutil.copymode(target, temporary)
    os.replace(temporary, target)


def file_stamp(path):
    """Identity of a file's current contents, or None when it cannot be read."""
    try:
        info = os.stat(path)
    except (OSError, TypeError, ValueError):
        return None
    return info.st_ino, info.st_mtime_ns, info.st_size
