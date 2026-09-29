"""Versioned URLs for static files, so browsers pick up new CSS/JS after an update.

``static_url("css/app.css")`` -> ``/static/css/app.css?v=3f9a1c2e``: a short hash of
the file's contents. The URL changes only when the file does, so browsers keep
caching it between updates but never keep an old copy after one. The hash is
recomputed when the file's modification time changes (e.g. a CSS rebuild during
development).
"""

import hashlib
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent / "static"

_cache: dict[str, tuple[int, str]] = {}  # path -> (mtime_ns, hash)


def static_url(path: str) -> str:
    file = (STATIC_DIR / path).resolve()
    if not file.is_relative_to(STATIC_DIR) or not file.is_file():
        return f"/static/{path}"
    mtime = file.stat().st_mtime_ns
    cached = _cache.get(path)
    if cached is None or cached[0] != mtime:
        cached = (mtime, hashlib.sha256(file.read_bytes()).hexdigest()[:8])
        _cache[path] = cached
    return f"/static/{path}?v={cached[1]}"
