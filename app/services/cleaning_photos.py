"""Validate cleaning photos and group them by house and room in OneDrive."""
import re
from io import BytesIO

from fastapi import HTTPException
from PIL import Image, ImageOps


def prepare(content: bytes) -> tuple[bytes, str, str]:
    """Return an oriented, metadata-free thumbnail and the original file type."""
    formats = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"),
               "WEBP": ("webp", "image/webp")}
    try:
        with Image.open(BytesIO(content), formats=list(formats)) as image:
            extension, mime = formats[image.format]
            # Reduce JPEGs in the decoder, without touching the original bytes.
            image.draft("RGB", (192, 192))
            if image.width * image.height > 50_000_000:
                raise HTTPException(422, "Photo exceeds the safe decoding limit. Choose a smaller image.")
            image.thumbnail((192, 192), Image.Resampling.LANCZOS)
            oriented = ImageOps.exif_transpose(image).convert("RGBA")
            thumb = Image.new("RGB", oriented.size, "white")
            thumb.paste(oriented, mask=oriented.getchannel("A"))
            output = BytesIO()
            thumb.save(output, "JPEG", quality=80, optimize=True)
            return output.getvalue(), extension, mime
    except Image.DecompressionBombError:
        raise HTTPException(422, "Photo exceeds the safe decoding limit. Choose a smaller image.") from None
    except (OSError, ValueError, SyntaxError, KeyError):
        raise HTTPException(422, "Cannot read this photo. Export it as JPG, PNG or WebP and try again.") from None


def folders(house, index):
    def clean(name):
        return re.sub(r'[^\w -]', '_', name)[:60].strip()
    return ["Airbnb", f"House {str(house['_id'])[:8]} {clean(house['name'])}",
            f"Room {index + 1} {clean(house['rooms'][index]['name'])}"]
