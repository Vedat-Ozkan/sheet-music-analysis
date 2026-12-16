from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass

from engine.render import xml_text


@dataclass(frozen=True)
class Picture:
    pillow: str
    name: str
    endings: tuple[str, ...]


PICTURES = {
    "jpeg": Picture("JPEG", "JPEG", (".jpg", ".jpeg")),
    "png": Picture("PNG", "PNG", (".png",)),
    "webp": Picture("WEBP", "WebP", (".webp",)),
    "heic": Picture("HEIF", "HEIC", (".heic", ".heif")),
    "tiff": Picture("TIFF", "TIFF", (".tif", ".tiff")),
}
HEAD = 65536
PDF_WITHIN = 1024
STARTS = (
    (b"MThd", "midi"), (b"\xff\xd8\xff", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"II*\0", "tiff"), (b"MM\0*", "tiff"),
    (b"\x0fSIBELIUS", "sibelius"), (b"ENIGMA BINARY FILE", "finale"), (b"FICHIER GUITAR PRO", "guitar pro"), (b"\x18FICHIER GUITAR PRO", "guitar pro"),
    (b"GIF8", "gif"), (b"BM", "bmp"), (b"ID3", "audio"), (b"\xff\xfb", "audio"), (b"\xff\xf3", "audio"), (b"\xff\xf2", "audio"),
    (b"\xff\xf1", "audio"), (b"\xff\xf9", "audio"), (b"fLaC", "audio"), (b"OggS", "audio"), (b"\xd0\xcf\x11\xe0", "office"),
    (b"Rar!", "archive"), (b"7z\xbc\xaf", "archive"), (b"\x1f\x8b", "archive"),
)
RIFF = {b"WEBP": "webp", b"WAVE": "audio", b"AVI ": "video"}
BRANDS = {b"heic": "heic", b"heix": "heic", b"heim": "heic", b"heis": "heic", b"mif1": "heic", b"avif": "avif", b"avis": "avif",
          b"M4A ": "audio", b"M4B ": "audio"}
INSIDE = ((r"\.mscx$", "musescore"), (r"^Content/score\.gpif$", "guitar pro"), (r"^NotationMetadata\.xml$", "finale"),
          (r"^scorelibrary\.dtn$", "dorico"), (r"^META-INF/container\.xml$", "musicxml"), (r"^\[Content_Types\]\.xml$", "office"))
WRITTEN = ((r"<score-(partwise|timewise)\b", "musicxml"), (r"<museScore\b", "musescore"), (r"<mei\b", "mei"), (r"(?i)<!doctype html|<html\b", "web page"))


def kind_of(data: bytes) -> str:
    if not data:
        return "empty"
    if data.startswith(b"PK\x03\x04"):
        return _inside_the_archive(data)
    if data.startswith(b"RIFF"):
        return RIFF.get(data[8:12], "unknown")
    if data[4:8] == b"ftyp":
        return BRANDS.get(data[8:12], "video")
    for start, kind in STARTS:
        if data.startswith(start):
            return kind
    text = xml_text(data[:HEAD]).lstrip()
    if text.startswith("<"):
        return next((kind for pattern, kind in WRITTEN if re.search(pattern, text)), "xml")
    if b"%PDF-" in data[:PDF_WITHIN]:
        return "pdf"
    if text.startswith("**"):
        return "humdrum"
    if re.match(r"X:\s*\d", text):
        return "abc"
    return "unknown" if "\0" in text else "text"


def _inside_the_archive(data: bytes) -> str:
    try:
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    except zipfile.BadZipFile:
        return "archive"
    return next((kind for pattern, kind in INSIDE if any(re.search(pattern, name) for name in names)), "archive")
