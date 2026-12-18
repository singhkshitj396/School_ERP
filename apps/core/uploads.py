import os

from django.core.exceptions import ValidationError

SIGNATURES = {
    ".pdf": b"%PDF-",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".png": b"\x89PNG\r\n\x1a\n",
}
CONTENT_TYPES = {
    ".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
}
DOCUMENT_EXTS = (".pdf", ".jpg", ".jpeg", ".png")
PHOTO_EXTS = (".jpg", ".jpeg", ".png")
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
MAX_PHOTO_BYTES = 2 * 1024 * 1024


def validate_upload(upload, *, allowed, max_bytes):
    """Checks extension, size and the file's first bytes. Returns the content type."""
    ext = os.path.splitext(upload.name or "")[1].lower()
    if ext not in allowed:
        raise ValidationError("Allowed file types: " + ", ".join(allowed) + ".")
    if upload.size > max_bytes:
        raise ValidationError(f"The file must be {max_bytes // (1024 * 1024)} MB or smaller.")
    head = upload.read(8)
    upload.seek(0)
    if not head.startswith(SIGNATURES[ext]):
        raise ValidationError("The file content does not match its type.")
    return CONTENT_TYPES[ext]