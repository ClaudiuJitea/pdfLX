"""Append another revision to a PDF that this session has already appended to.

MuPDF can append the changes of an open document to its file only once: it keeps
writing at the size the file had when it was opened, so a second save would replace
the first one. Later revisions are therefore written from a fresh copy of the file,
which receives the objects that differ from the document being edited.
"""
import os
import shutil

try:
    import pymupdf as fitz
except ImportError:
    import fitz

from .paths import replace_file

# Written by the save itself; they describe the file, not the document.
FILE_STRUCTURE = ('/XRef', '/ObjStm')
FREED = 'null'


def _content(doc, xref):
    """An object as (text, raw stream or None, type); freed objects read as ``FREED``."""
    try:
        text = doc.xref_object(xref, compressed=True)
        if text == FREED:
            return FREED, None, ''
        stream = doc.xref_stream_raw(xref) if doc.xref_is_stream(xref) else None
        return text, stream, doc.xref_get_key(xref, 'Type')[1]
    except (RuntimeError, ValueError, fitz.mupdf.FzErrorBase):
        return FREED, None, ''


def _write_object(source, target, xref, text, stream):
    target.update_object(xref, text)
    if stream is not None:
        target.update_stream(xref, stream, new=True, compress=False)
        # update_stream() stores plain data and drops the filters the raw data needs.
        for key in ('Filter', 'DecodeParms'):
            kind, value = source.xref_get_key(xref, key)
            if kind != 'null':
                target.xref_set_key(xref, key, value)


def copy_changes(source, target):
    """Give ``target``, an earlier revision of ``source``, the same objects; returns how many changed."""
    changed = 0
    while target.xref_length() < source.xref_length():
        target.get_new_xref()
    for xref in range(1, source.xref_length()):
        text, stream, kind = _content(source, xref)
        if kind in FILE_STRUCTURE:
            continue
        old_text, old_stream, old_kind = _content(target, xref)
        if text == FREED and old_kind in FILE_STRUCTURE:
            continue
        if (text, stream) != (old_text, old_stream):
            _write_object(source, target, xref, text, stream)
            changed += 1
    for key in ('Root', 'Info'):
        kind, value = source.xref_get_key(-1, key)
        if kind != 'null' and (kind, value) != target.xref_get_key(-1, key):
            target.xref_set_key(-1, key, value)
            changed += 1
    return changed


def append_revision(doc, path, password=''):
    """Append the changes of ``doc`` to ``path``; the earlier contents stay byte for byte."""
    target = os.path.realpath(path)
    temporary = f'{target}.tmp_save'
    try:
        shutil.copyfile(target, temporary)
        with fitz.open(temporary, filetype='pdf') as revision:
            if revision.needs_pass and not revision.authenticate(password):
                raise ValueError('Could not authenticate the encrypted save copy.')
            if copy_changes(doc, revision):
                revision.save(temporary, incremental=True, encryption=fitz.PDF_ENCRYPT_KEEP)
        with fitz.open(temporary, filetype='pdf') as written:
            if written.is_repaired:
                raise ValueError('The appended revision could not be read back.')
        replace_file(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
