"""Immutable raster objects in the thread archive. No library filename is an asset ID."""
import hashlib
import io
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
    managed = record.raw.get('artwork')
    if isinstance(managed, dict) and field in managed:
        assignment = managed[field]
        return assignment['digest'] if assignment is not None else None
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
    return publish(data, threads_dir)


def publish(data, threads_dir):
    digest = hashlib.sha256(data).hexdigest()
    path = object_path(threads_dir, digest)
    if not os.path.isfile(path):
        folder = os.path.dirname(path)
        os.makedirs(folder, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            try:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
                tmp.close()
                try:
                    os.link(tmp.name, path)  # atomically publish, never clobber a winner
                except FileExistsError:
                    pass
            finally:
                tmp.close()
                if os.path.exists(tmp.name):
                    os.unlink(tmp.name)
    return digest


CHARACTER_SLOTS = ('card', 'avatar', 'display', 'background')
PERSONA_SLOTS = ('avatar', 'display')


def validate_slots(slots, allowed):
    if not isinstance(slots, dict) or slots.keys() - set(allowed):
        raise ValueError('Invalid artwork slots')
    for slot, assignment in slots.items():
        if assignment is None:
            continue
        if not isinstance(assignment, dict) or set(assignment) != {'digest', 'fit', 'x', 'y', 'zoom', 'aspect'}:
            raise ValueError('Invalid artwork assignment')
        digest = assignment['digest']
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('Invalid artwork digest')
        if assignment['fit'] not in ('cover', 'contain') or assignment['aspect'] not in ('1:1', '3:4', '4:3', '16:9'):
            raise ValueError('Invalid artwork framing')
        if slot == 'avatar' and assignment['aspect'] != '1:1':
            raise ValueError('Message avatars must be square')
        for key, lo, hi in [('x', 0, 100), ('y', 0, 100), ('zoom', 100, 300)]:
            item = assignment[key]
            if type(item) is not int or not lo <= item <= hi:
                raise ValueError('Invalid artwork framing range')


def display_slot(record):
    if 'display' in (record.raw.get('artwork') or {}) or record.raw.get('display'):
        return 'display'
    # Only a legacy background, not a managed conversation background, doubles as display.
    return None if 'background' in (record.raw.get('artwork') or {}) else 'background'


def upload(data, threads_dir):
    from PIL import Image, UnidentifiedImageError

    if len(data) > LIMIT or not media_type(data):
        raise ValueError('Use PNG, JPEG, GIF or WebP (under 16 MiB)')
    try:
        with Image.open(io.BytesIO(data), formats=['PNG', 'JPEG', 'GIF', 'WEBP']) as image:
            w, h = image.size
            if not 1 <= w <= 4096 or not 1 <= h <= 4096 or w * h > 12_000_000:
                raise ValueError('Artwork exceeds decoded dimension limits')
            # Walk at most 120 frames, and do not scan an unbounded GIF n_frames.
            pixels = 0
            for frame in range(121):
                try:
                    image.seek(frame)
                except EOFError:
                    break
                pixels += image.width * image.height
                if frame == 120 or pixels > 48_000_000:
                    raise ValueError('Artwork exceeds animation limits')
                image.load()
    except (OSError, SyntaxError, OverflowError, Image.DecompressionBombError, UnidentifiedImageError):
        raise ValueError('Invalid or unsupported artwork') from None
    return publish(data, threads_dir)
