"""Keep the images of one turn within what a task request can carry (ADR 0025).

The chat accepts files of 20 MB each, and earlier images of the conversation
are attached again. The Host scales every image to 2048 pixels before the model
sees it, so doing that earlier for a very large turn loses nothing.
"""
from __future__ import annotations

import base64
import io
import logging

logger = logging.getLogger(__name__)
# Base64 characters. Half of the portal's TASK_BODY_LIMIT; text uses the rest.
TURN_IMAGE_BUDGET = 24 * 1024 * 1024
# Smaller images are not worth another encoding.
KEEP_BELOW = 1024 * 1024
MAX_EDGE = 2048


def _smaller(url):
    from PIL import Image, ImageOps
    header, _, data = url.partition(',')
    if not header.startswith('data:image/') or not header.endswith(';base64'):
        return url
    with Image.open(io.BytesIO(base64.b64decode(data))) as source:
        image = ImageOps.exif_transpose(source)
        image.thumbnail((MAX_EDGE, MAX_EDGE))
        if image.mode in ('RGBA', 'LA', 'PA') or 'transparency' in image.info:
            image = image.convert('RGBA')
            page = Image.new('RGB', image.size, 'white')
            page.paste(image, mask=image.getchannel('A'))
            image = page
        output = io.BytesIO()
        image.convert('RGB').save(output, 'JPEG', quality=90)
    result = 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode('ascii')
    return result if len(result) < len(url) else url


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
