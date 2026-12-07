import os

from django.conf import settings
from django.core.exceptions import ValidationError


def max_upload_bytes() -> int:
    """Per-file limit for bills and attachments (settings.MAX_UPLOAD_MB, default 50 MB)."""
    return settings.MAX_UPLOAD_MB * 1024 * 1024

# Accepted file types, checked by the file's first bytes ("magic number"),
# not just its extension, so a renamed .exe can't be uploaded as a bill.
_SIGNATURES = {
    ".pdf": [b"%PDF-"],
    ".jpg": [b"\xff\xd8\xff"],
    ".jpeg": [b"\xff\xd8\xff"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".webp": [b"RIFF"],  # plus "WEBP" at bytes 8-12, checked below
}
ALLOWED_EXTENSIONS = tuple(_SIGNATURES)


def validate_bill_file(f):
    ext = os.path.splitext(f.name)[1].lower()
    if ext not in _SIGNATURES:
        raise ValidationError("Upload a PDF, JPG, PNG or WEBP file.")
    if f.size > max_upload_bytes():
        raise ValidationError(f"The file is larger than {settings.MAX_UPLOAD_MB} MB. "
                              "Scan at a lower resolution, or save the PDF as a smaller file.")

    pos = f.tell() if hasattr(f, "tell") else 0
    f.seek(0)
    head = f.read(16)
    f.seek(pos)

    ok = any(head.startswith(sig) for sig in _SIGNATURES[ext])
    if ext == ".webp":
        ok = ok and head[8:12] == b"WEBP"
    if not ok:
        raise ValidationError("This file's contents don't match its type. Upload a real PDF or image.")
