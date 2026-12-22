"""Deterministic, recursive discovery without following symbolic links."""

import os
import stat
from collections.abc import Iterator
from pathlib import Path

from visionaudit.models import DiscoveryIssue


def discover_files(root: Path, issues: list[DiscoveryIssue]) -> Iterator[Path]:
    def note(path: Path, reason: str) -> None:
        relative = path.relative_to(root).as_posix()
        # Unix filenames may contain non-UTF-8 bytes. Preserve a safe display form
        # in diagnostics instead of allowing JSON serialization to abort the scan.
        display = relative.encode("utf-8", errors="backslashreplace").decode("utf-8")
        issues.append(DiscoveryIssue(relative_path=display, reason=reason))

    def valid_name(path: Path) -> bool:
        try:
            path.relative_to(root).as_posix().encode("utf-8")
        except UnicodeEncodeError:
            note(path, "invalid_filename_encoding")
            return False
        return True

    def onerror(exc: OSError) -> None:
        path = Path(exc.filename) if exc.filename else root
        if path == root:
            raise exc
        note(path, "directory_unreadable")

    for directory, dirs, files in os.walk(root, topdown=True, onerror=onerror, followlinks=False):
        parent = Path(directory)
        dirs.sort()
        for name in dirs[:]:
            path = parent / name
            if not valid_name(path):
                dirs.remove(name)
                continue
            try:
                mode = path.lstat().st_mode
            except OSError:
                note(path, "filesystem_error")
                dirs.remove(name)
                continue
            if stat.S_ISLNK(mode):
                note(path, "symlink_skipped")
                dirs.remove(name)

        for name in sorted(files):
            path = parent / name
            if not valid_name(path):
                continue
            try:
                mode = path.lstat().st_mode
            except OSError:
                note(path, "filesystem_error")
                continue
            if stat.S_ISREG(mode):
                yield path
            elif stat.S_ISLNK(mode):
                note(path, "symlink_skipped")
            else:
                note(path, "non_regular_file_skipped")
