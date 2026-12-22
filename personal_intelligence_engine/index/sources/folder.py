"""Scan a local folder (e.g. synced by Syncthing) for indexable files.

Safety and hygiene rules:
- symlinks (files and directories) are never followed, and every path must
  resolve inside the source root;
- Syncthing temporaries/conflicts, Obsidian/Git metadata and dotfiles are
  ignored, plus patterns from ``.pieignore`` at the root (fnmatch on the POSIX
  relative path; a trailing ``/`` matches a directory);
- files modified less than ``stability_seconds`` ago are left for the next run
  (Syncthing may still be writing them), and files above ``max_bytes`` (``max_pdf_bytes`` for
  PDFs) are skipped.
"""

from __future__ import annotations

import fnmatch
import os
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

SUPPORTED_SUFFIXES = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".pdf": "application/pdf",
}
DEFAULT_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_PDF_BYTES = 50 * 1024 * 1024
DEFAULT_STABILITY_SECONDS = 30
PIEIGNORE = ".pieignore"

# Installed packages inside code projects: thousands of files that are not the user's.
_IGNORED_DIRS = frozenset({"node_modules", "site-packages", "venv", "__pycache__"})
_IGNORED_FILE_PATTERNS = ("*.sync-conflict-*", ".syncthing.*.tmp", "~syncthing~*.tmp")


@dataclass(frozen=True)
class ScannedFile:
    rel_path: str
    path: Path
    mime: str
    mtime_ns: int
    size: int


@dataclass
class ScanResult:
    files: dict[str, ScannedFile] = field(default_factory=dict)
    # Every eligible path that exists, including skipped and deferred ones, so
    # those are not mistaken for deleted files.
    present: set[str] = field(default_factory=set)
    skipped: int = 0  # oversized files
    deferred: int = 0  # modified too recently


def scan_folder(
    root: Path,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_pdf_bytes: int = DEFAULT_MAX_PDF_BYTES,
    stability_seconds: float = DEFAULT_STABILITY_SECONDS,
    now: float | None = None,
) -> ScanResult:
    root = Path(root).resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"Source folder '{root}' does not exist or is not a directory.")
    ignore = _load_pieignore(root)
    cutoff_ns = int(((now if now is not None else time.time()) - stability_seconds) * 1_000_000_000)
    result = ScanResult()

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        rel_dir = PurePosixPath(current.relative_to(root).as_posix())
        dirnames[:] = sorted(
            name
            for name in dirnames
            if not name.startswith(".")
            and name not in _IGNORED_DIRS
            and not (current / name).is_symlink()
            and not _matches(ignore, rel_dir / name, is_dir=True)
        )
        for name in sorted(filenames):
            path = current / name
            rel = rel_dir / name
            mime = SUPPORTED_SUFFIXES.get(path.suffix.lower())
            if mime is None or name.startswith(".") or path.is_symlink():
                continue
            if any(fnmatch.fnmatch(name, pattern) for pattern in _IGNORED_FILE_PATTERNS):
                continue
            if _matches(ignore, rel, is_dir=False):
                continue
            if not path.resolve().is_relative_to(root):
                continue
            rel_path = str(rel)
            result.present.add(rel_path)
            stat = path.stat()
            if stat.st_size > (max_pdf_bytes if mime == "application/pdf" else max_bytes):
                result.skipped += 1
                continue
            if stat.st_mtime_ns > cutoff_ns:
                result.deferred += 1
                continue
            result.files[rel_path] = ScannedFile(rel_path, path, mime, stat.st_mtime_ns, stat.st_size)
    return result


def _load_pieignore(root: Path) -> list[str]:
    path = root / PIEIGNORE
    if not path.is_file():
        return []
    patterns = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            patterns.append(line)
    return patterns


def _matches(patterns: list[str], rel: PurePosixPath, *, is_dir: bool) -> bool:
    text = str(rel)
    for pattern in patterns:
        if pattern.endswith("/"):
            if is_dir and (fnmatch.fnmatch(text, pattern.rstrip("/")) or fnmatch.fnmatch(rel.name, pattern.rstrip("/"))):
                return True
            continue
        if fnmatch.fnmatch(text, pattern) or fnmatch.fnmatch(rel.name, pattern):
            return True
    return False
