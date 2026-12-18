"""Filesystem helpers for files that hold personal data."""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

PRIVATE_UMASK = 0o077
OWNER_ONLY_FILE_MODE = 0o600


def apply_private_umask() -> int:
    """Make files and directories created by this process owner-only; return the previous umask."""
    return os.umask(PRIVATE_UMASK)


def restrict_to_owner(path: Path) -> None:
    """Set an existing file to 0600 on POSIX; no-op on other platforms or for missing files."""
    if os.name != "posix" or not path.exists():
        return
    try:
        path.chmod(OWNER_ONLY_FILE_MODE)
    except PermissionError:
        logger.warning("Could not restrict permissions of %s (not owned by this user?)", path.name)
