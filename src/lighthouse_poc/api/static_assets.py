"""The built UI's hashed files, compressed and cached (item PF6, ``docs/spec-performance.md``).

``npm run build`` writes a brotli (``.br``) and a gzip (``.gz``) copy next to each JS, CSS and SVG file
(``apps/lighthouse_demo/web/scripts/compress.mjs``). ``CompressedAssets`` sends the copy the browser accepts, with
``Content-Encoding`` and ``Vary: Accept-Encoding``, and the original otherwise. Every file under ``/assets`` has a
content hash in its name, so it is cached for a year and never revalidated (``immutable``); ``index.html``, which names
them, is served elsewhere with ``no-cache``. Nothing is compressed per request, and API responses (JSON, event streams)
are not touched.
"""

from __future__ import annotations

import mimetypes
import os
import stat
from pathlib import Path

import anyio
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

CACHE_FOREVER = "public, max-age=31536000, immutable"
ENCODINGS = (("br", ".br"), ("gzip", ".gz"))  # preferred first
COMPRESSED = (".js", ".css", ".svg")


def accepted_encodings(header: str | None) -> set[str]:
    """The codings an ``Accept-Encoding`` header allows (``q=0`` refuses one; ``*`` allows the rest)."""
    allowed: set[str] = set()
    for part in (header or "").split(","):
        name, *params = [p.strip().lower() for p in part.split(";")]
        if not name:
            continue
        q = next((p.split("=", 1)[1] for p in params if p.startswith("q=")), "1")
        try:
            if float(q) <= 0:
                continue
        except ValueError:
            continue
        allowed.update(e for e, _ in ENCODINGS) if name == "*" else allowed.add(name)
    return allowed


def built_file(dist: Path, path: str) -> Path | None:
    """The file of the built UI that ``path`` names, or None (X-73).

    ``path`` comes from the request: it may climb out with ``..``, be absolute or follow a link, so only a file that
    still lies inside ``dist`` once resolved is served.
    """
    try:
        root = dist.resolve()
        candidate = (root / path).resolve()
        return candidate if candidate.is_relative_to(root) and candidate.is_file() else None
    except (OSError, ValueError):  # a name no file system takes (too long, a null byte): not one of the UI's files
        return None


class CompressedAssets(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = None
        if path.endswith(COMPRESSED) and scope["method"] in ("GET", "HEAD"):
            allowed = accepted_encodings(Headers(scope=scope).get("accept-encoding"))
            for encoding, suffix in ENCODINGS:
                if encoding in allowed:
                    response = await self._variant(path, suffix, scope, encoding)
                    if response is not None:
                        break
        if response is None:
            response = await super().get_response(path, scope)
        if response.status_code in (200, 206, 304):
            response.headers["Cache-Control"] = CACHE_FOREVER
        if path.endswith(COMPRESSED):
            response.headers["Vary"] = "Accept-Encoding"
        return response

    async def _variant(self, path: str, suffix: str, scope: Scope, encoding: str) -> Response | None:
        """The compressed copy as the original's type, or None when there is none (an older build)."""
        try:
            full_path, found = await anyio.to_thread.run_sync(self.lookup_path, path + suffix)
        except (OSError, ValueError, PermissionError):
            return None
        if found is None or not stat.S_ISREG(found.st_mode):
            return None
        response = self.file_response(full_path, found, scope)
        response.headers["Content-Encoding"] = encoding
        media_type = mimetypes.guess_type(os.path.basename(path))[0] or "application/octet-stream"
        response.headers["Content-Type"] = (
            f"{media_type}; charset=utf-8" if media_type.startswith("text/") else media_type
        )
        return response
