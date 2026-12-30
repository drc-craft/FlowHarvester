"""Canonicalize configured roots once. Reject links below those trust boundaries."""
import stat
from pathlib import Path


def redirected(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def contained(root, path):
    # WindowsPath comparisons fold case. Resolve both sides to expand 8.3 aliases.
    root, path = Path(root), Path(path)
    if ":" in str(path)[len(path.drive):] or redirected(root) or not path.resolve().is_relative_to(root.resolve()):
        return False
    for part in (path, *path.parents):
        if part == root:
            break
        if redirected(part):
            return False
    return True
