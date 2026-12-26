"""Build a deterministic standard-library Python zip application."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

base = Path(__file__).resolve().parent
with ZipFile(base / "lab_export.pyz", "w") as z:
    for source, target in (
        (base / "lab_export.py", "__main__.py"),
        (base.parent / "server" / "parser.py", "server/parser.py"),
        (None, "server/__init__.py"),
    ):
        z.writestr(
            ZipInfo(target),
            source.read_bytes() if source else b"",
            compress_type=ZIP_DEFLATED,
        )
