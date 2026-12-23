"""File identification by content (never by extension alone) and safety limits."""
import io
import zipfile

from .config import settings
from .errors import PermanentError

EXTENSIONS = {"pdf": "pdf", "jpg": "image", "jpeg": "image", "png": "image", "tif": "image", "tiff": "image",
              "xlsx": "xlsx", "xls": "xls", "csv": "csv"}


def sniff(filename: str, head: bytes) -> str:
    """Returns the kind, or raises PermanentError when content and extension disagree."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    want = EXTENSIONS.get(ext)
    if not want:
        raise PermanentError("unsupported_type", f"File type '.{ext}' is not supported.")
    if not head:
        raise PermanentError("empty_file", "The file is empty.")
    if b"%PDF-" in head[:1024]:
        got = "pdf"
    elif head[:3] == b"\xff\xd8\xff" or head[:8] == b"\x89PNG\r\n\x1a\n" or head[:4] in (b"II*\0", b"MM\0*"):
        got = "image"
    elif head[:4] == b"PK\x03\x04":
        got = "xlsx"
    elif head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        got = "xls"
    elif want == "csv" and (b"\0" not in head or head[:2] in (b"\xff\xfe", b"\xfe\xff")):
        got = "csv"
    else:
        got = None
    if got != want:
        raise PermanentError("content_mismatch", f"The content of this file is not valid .{ext} data (damaged or renamed file).")
    return got


def check_zip(data_or_path):
    """Refuse zip bombs before openpyxl unpacks them."""
    try:
        with zipfile.ZipFile(io.BytesIO(data_or_path) if isinstance(data_or_path, bytes) else data_or_path) as z:
            infos = z.infolist()
            size, packed = sum(i.file_size for i in infos), sum(i.compress_size for i in infos) or 1
    except zipfile.BadZipFile:
        raise PermanentError("corrupted", "The workbook is damaged and cannot be opened.")
    if size > 1_500_000_000 or (size > 50_000_000 and size / packed > 200):
        raise PermanentError("unsafe_archive", "The workbook expands to an unsafe size.")
