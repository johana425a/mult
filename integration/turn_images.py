"""Make the images of a turn something the Host and one request can take (ADR 0025).

The Host ends the turn on a picture that it does not take, and the chat attaches
earlier pictures again, so one such picture used to end every later question of
the conversation too. The learner cannot see any of its rules: a JPEG that is
named .png, a scan saved as TIFF, a screenshot of a whole chat.

The chat also accepts files of 20 MB each. The Host scales every image to 2048
pixels before the model sees it, so doing that earlier for a very large turn
loses nothing.
"""
from __future__ import annotations

import base64
import dataclasses
import io
import logging
import math

logger = logging.getLogger(__name__)
# Base64 characters. Half of the portal's TASK_BODY_LIMIT; text uses the rest.
TURN_IMAGE_BUDGET = 24 * 1024 * 1024
# Smaller images are not worth another encoding.
KEEP_BELOW = 1024 * 1024
MAX_EDGE = 2048
# What the Host takes: dsh-attachment-local, ImageMediaType and DEFAULT_MAX_IMAGE_*.
HOST_FORMATS = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'MPO': 'image/jpeg',
                'WEBP': 'image/webp', 'GIF': 'image/gif'}
HOST_MAX_EDGE = 8192
HOST_MAX_PIXELS = 64_000_000
HOST_MAX_BYTES = 20 * 1024 * 1024
# A longer picture is cut instead of scaled: nobody can read a chat of twenty
# screens in 2048 pixels. The pieces overlap by more than one line of text.
LONG_RATIO = 3
MAX_PIECES = 12
OVERLAP = 96


class UnreadablePicture(ValueError):
    """Nothing here can decode the picture."""

    # For the learner; the page translates it (web/locales/*/standalone.json).
    notice = 'This picture is damaged, or its format cannot be opened here. Save it as JPG or PNG and attach that.'


class MissingPicture(UnreadablePicture):
    notice = 'The saved copy of this picture is gone. Attach it again.'


def _jpeg(image):
    """The base64 of an opened picture, upright, on white and at most MAX_EDGE long."""
    from PIL import Image
    image.thumbnail((MAX_EDGE, MAX_EDGE))
    if image.mode in ('RGBA', 'LA', 'PA') or 'transparency' in image.info:
        image = image.convert('RGBA')
        page = Image.new('RGB', image.size, 'white')
        page.paste(image, mask=image.getchannel('A'))
        image = page
    output = io.BytesIO()
    image.convert('RGB').save(output, 'JPEG', quality=90)
    return base64.b64encode(output.getvalue()).decode('ascii')


def _smaller(url):
    from PIL import Image, ImageOps
    header, _, data = url.partition(',')
    if not header.startswith('data:image/') or not header.endswith(';base64'):
        return url
    with Image.open(io.BytesIO(base64.b64decode(data))) as source:
        result = 'data:image/jpeg;base64,' + _jpeg(ImageOps.exif_transpose(source))
    return result if len(result) < len(url) else url


def _pieces(image):
    """The parts of a very long picture, from its top or its left side."""
    width, height = image.size
    long, tall = max(width, height), height >= width
    step = max(MAX_EDGE, math.ceil(long / MAX_PIECES) + OVERLAP)
    start = 0
    while True:
        end = min(start + step, long)
        yield image.crop((0, start, width, end) if tall else (start, 0, end, height))
        if end == long:
            return
        start = end - OVERLAP


def host_pictures(data):
    """One picture as the Host takes it: ``[(media type, base64), ...]``.

    There is more than one entry only for a very long picture, in reading order.
    """
    from PIL import Image, ImageOps
    try:
        raw = base64.b64decode(data)
        with Image.open(io.BytesIO(raw)) as source:
            media_type = HOST_FORMATS.get(source.format)
            edge = max(source.size)
            if (media_type and edge <= HOST_MAX_EDGE and len(raw) <= HOST_MAX_BYTES
                    and source.width * source.height <= HOST_MAX_PIXELS):
                return [(media_type, data)]
            image = ImageOps.exif_transpose(source)
            if edge > HOST_MAX_EDGE and edge > LONG_RATIO * min(source.size):
                return [('image/jpeg', _jpeg(piece)) for piece in _pieces(image)]
            return [('image/jpeg', _jpeg(image))]
    except Exception as exc:
        raise UnreadablePicture(f'{type(exc).__name__}: {exc}') from exc


def _bytes_of(attachment):
    """The base64 of an attached picture; None for one that only the web has."""
    from deeptutor.services.storage import parse_attachment_url, read_attachment
    if attachment.base64:
        return attachment.base64
    if attachment.url and parse_attachment_url(attachment.url) is None:
        return None
    data = read_attachment(attachment.url)
    if data is None:
        raise MissingPicture('the stored file is gone')
    return base64.b64encode(data).decode('ascii')


def readable_pictures(attachments):
    """Return the attachments with pictures the Host takes, those left out, and notes.

    Every picture left out comes with the sentence for the learner. The notes are
    for the model. Without them it would describe a picture that it never got, or
    take the pieces of one screenshot for different pictures.
    """
    ready, unread, notes = [], [], []
    for item in attachments:
        if item.type != 'image':
            ready.append(item)
            continue
        name = item.filename or 'picture'
        try:
            data = _bytes_of(item)
            parts = None if data is None else host_pictures(data)
        except UnreadablePicture as exc:
            logger.warning('Left out an attached picture that cannot be opened: %s', exc)
            unread.append((item, exc.notice))
            notes.append(f'[The picture "{name}" could not be opened on this computer, so you did not get it. '
                         'Do not describe it. When the question needs it, say that you cannot see it.]')
            continue
        if parts is None:
            ready.append(item)
            continue
        if len(parts) > 1:
            notes.append(f'[The picture "{name}" is very long. You get it as {len(parts)} pictures in reading '
                         'order; each repeats a little of the one before it.]')
        ready.extend(dataclasses.replace(item, base64=part, mime_type=media_type) for media_type, part in parts)
    return ready, unread, notes


def fit_images(images):
    """Return the images unchanged unless together they exceed the budget."""
    if sum(map(len, images)) <= TURN_IMAGE_BUDGET:
        return images
    result = []
    for url in images:
        if len(url) > KEEP_BELOW:
            try:
                url = _smaller(url)
            except Exception as exc:
                # An unusual image is sent as it is; the Host reports its fault.
                logger.warning('Could not scale a large source image: %s', type(exc).__name__)
        result.append(url)
    return result
