"""Compact and write a PDF, using a separate process for large documents.

PyMuPDF holds Python's global lock while it works, so even a thread would freeze the window.
The document being edited is never touched: only a serialized copy of it is compacted.
"""
import json
import logging
import os
import subprocess
import sys
import threading

try:
    import pymupdf as fitz
except ImportError:
    import fitz

logger = logging.getLogger(__name__)

# Below both limits compacting takes well under half a second.
LARGE_BYTES = 8 * 1024 * 1024
LARGE_OBJECTS = 10000


def is_large(doc, payload):
    return len(payload) > LARGE_BYTES or doc.xref_length() > LARGE_OBJECTS


def write_compact(payload, path, password=''):
    """Write a compacted copy of a serialized document."""
    with fitz.open(stream=payload, filetype='pdf') as output:
        if output.needs_pass and not output.authenticate(password):
            raise ValueError('Could not authenticate the encrypted save copy.')
        output.save(path, garbage=4, deflate=True, encryption=fitz.PDF_ENCRYPT_KEEP)


def _run_worker(payload, path, password):
    """Let another process write the file: '' on success, an error text, or None if it did not run."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = f'import sys; sys.path.insert(0, {root!r}); from pdflx.save_worker import main; main()'
    try:
        # -P: do not import modules from the current directory.
        process = subprocess.Popen([sys.executable, '-P', '-c', code], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        with process:
            process.stdin.write(json.dumps({'path': path, 'password': password}).encode() + b'\n')
            process.stdin.write(payload)
            process.stdin.close()
            reply = process.stdout.read()
        return json.loads(reply.splitlines()[-1])['error']
    except (OSError, ValueError, IndexError, KeyError, TypeError) as error:
        logger.warning('The save process did not finish: %r', error)
        return None


def write_in_background(payload, path, password=''):
    """Like ``write_compact``, but the window stays responsive until this returns."""
    from gi.repository import GLib
    loop = GLib.MainLoop()
    replies = []

    def work():
        try:
            replies.append(_run_worker(payload, path, password))
        finally:
            GLib.idle_add(loop.quit)
    threading.Thread(target=work, daemon=True).start()
    loop.run()
    error = replies[0] if replies else None
    if error is None:
        write_compact(payload, path, password)
    elif error:
        raise ValueError(error)


def main():
    """The other process: a JSON line and the document on stdin, a JSON line on stdout."""
    job = json.loads(sys.stdin.buffer.readline())
    try:
        write_compact(sys.stdin.buffer.read(), job['path'], job['password'])
        error = ''
    except Exception as failure:
        error = getattr(failure, 'strerror', None) or str(failure) or type(failure).__name__
    print('\n' + json.dumps({'error': error}), flush=True)
