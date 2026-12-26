"""Validate cleaning photos and group them by house and room in OneDrive."""
import re
from io import BytesIO

from fastapi import HTTPException
from PIL import Image


def validate(content, mime):
    formats = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
    try:
        with Image.open(BytesIO(content), formats=list(formats)) as image:
            if formats[image.format] != mime or image.width * image.height > 50000000:
                raise ValueError
            extension = image.format.lower()
            image.verify()
            return extension
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(422, "Choose a valid JPEG, PNG or WebP photo up to 50 megapixels.") from None


def folders(house, index):
    def clean(name):
        return re.sub(r'[^\w -]', '_', name)[:60].strip()
    return ["Airbnb", f"House {str(house['_id'])[:8]} {clean(house['name'])}",
            f"Room {index + 1} {clean(house['rooms'][index]['name'])}"]
