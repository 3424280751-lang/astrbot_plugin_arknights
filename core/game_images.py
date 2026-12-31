"""Bounded downloads and verified cache reads for public game artwork."""

from __future__ import annotations

import re
import time
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from PIL import Image

_PUBLIC = re.compile(
    r"https://(?:torappu\.prts\.wiki/assets/"
    r"|cdn\.jsdelivr\.net/gh/(?:Aceship/Arknight-Images|yuanyan3060/ArknightsGameResource)@main/"
    r"|raw\.githubusercontent\.com/(?:Aceship/Arknight-Images|yuanyan3060/ArknightsGameResource)/main/)"
    r"(?:[\w-]+/)*(?:[\w.@+-]|%23)+\.png"
)
MAX_IMAGE_BYTES = 8_000_000


def game_image(url: str) -> bool:
    return bool(_PUBLIC.fullmatch(url))


def verified(body: bytes) -> bool:
    if not body or len(body) > MAX_IMAGE_BYTES:
        return False
    try:
        with Image.open(BytesIO(body)) as im:
            if (
                im.format not in {"PNG", "WEBP", "JPEG"}
                or im.width * im.height > 20_000_000
            ):
                return False
            im.verify()
        return True
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


def read_asset(path: Path, validate: bool):
    """Return the original timestamp too. Serving stale data must not renew it."""
    try:
        info = path.stat()
        if info.st_size > MAX_IMAGE_BYTES + 128:
            return None
        header, body = path.read_bytes().split(b"\n", 1)
        mime = header.decode("ascii")
        if (
            not mime.startswith("image/")
            or not body
            or (validate and not verified(body))
        ):
            return None
        return (body, mime), info.st_mtime
    except (OSError, ValueError):
        return None


class GameImages:
    """Retry public image GETs only when a local, unauthenticated proxy is down."""

    def __init__(self, proxy_url: str):
        proxy = urlsplit(proxy_url)
        self.local_proxy = (
            proxy.scheme in {"http", "https", "socks5"}
            and proxy.hostname in {"localhost", "127.0.0.1", "::1"}
            and proxy.username is None
            and proxy.password is None
        )
        self.direct_until = 0.0
        self.client: httpx.AsyncClient | None = None

    async def close(self):
        if self.client is not None:
            await self.client.aclose()
            self.client = None

    async def _direct(self, url):
        if not game_image(url):
            return None
        if self.client is None:
            self.client = httpx.AsyncClient(
                timeout=4,
                follow_redirects=False,
                trust_env=False,
                limits=httpx.Limits(max_connections=12),
            )
        async with self.client.stream("GET", url) as response:
            mime = response.headers.get("content-type", "").split(";")[0]
            if response.status_code != 200 or not mime.startswith("image/"):
                return None
            buf = bytearray()
            async for chunk in response.aiter_bytes():
                if len(buf) + len(chunk) > MAX_IMAGE_BYTES:
                    return None
                buf.extend(chunk)
            if verified(buf):
                return bytes(buf), mime
        return None

    async def fetch(self, route, urls, attempts):
        public = game_image(route.request.url)
        for url in urls:
            fallback = public and self.local_proxy and game_image(url)
            if not fallback or time.monotonic() >= self.direct_until:
                try:
                    response = await route.fetch(
                        url=url, timeout=4500 if public else 30000
                    )
                    attempts.append(f"{url}: HTTP {response.status}")
                    mime = response.headers.get("content-type", "image/png").split(";")[
                        0
                    ]
                    if response.status == 200 and mime.startswith("image/"):
                        body = await response.body()
                        if body and (not public or verified(body)):
                            return body, mime
                    continue
                except Exception as exc:
                    attempts.append(f"{url}: {type(exc).__name__}")
                    if not fallback or not re.search(
                        r"ECONNREFUSED|ERR_PROXY_CONNECTION_FAILED", str(exc)
                    ):
                        continue
                    self.direct_until = time.monotonic() + 30
            try:
                result = await self._direct(url)
                if result:
                    return result
            except httpx.HTTPError as exc:
                attempts.append(f"{url}: {type(exc).__name__}")
        return None
