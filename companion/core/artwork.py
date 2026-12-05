"""Immutable raster objects in the thread archive. No library filename is an asset ID."""
import hashlib
import os
import re
import tempfile

from companion.core.paths import contained_path

LIMIT = 16 * 1024 * 1024


def media_type(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def object_path(threads_dir, digest):
    if not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('invalid artwork id')
    return contained_path(contained_path(threads_dir, 'artwork'), digest)


def capture(record, field, threads_dir):
    rel = record.raw.get(field)
    if not isinstance(rel, str) or not rel or not record.directory:
        return None
    try:
        source = contained_path(record.directory, rel)
        if not os.path.isfile(source):
            return None
        with open(source, 'rb') as stream:
            data = stream.read(LIMIT + 1)
    except (OSError, ValueError):
        return None
    if len(data) > LIMIT or not media_type(data):
        return None
    digest = hashlib.sha256(data).hexdigest()
    path = object_path(threads_dir, digest)
    if not os.path.isfile(path):
        folder = os.path.dirname(path)
        os.makedirs(folder, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            try:
                tmp.write(data)
                tmp.close()
                os.replace(tmp.name, path)
            finally:
                tmp.close()
                if os.path.exists(tmp.name):
                    os.unlink(tmp.name)
    return digest
