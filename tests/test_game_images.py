"""No network, browser or account is used in these regression tests."""

import hashlib
import os
import time
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from PIL import Image

from core.cards import build_note_context
from core.game_images import GameImages, game_image, verified
from core.render import Renderer

URL = "https://cdn.jsdelivr.net/gh/yuanyan3060/ArknightsGameResource@main/skin/char_421_crow_2b.png"
PROXY = "http://127.0.0.1:7890"


def png():
    buf = BytesIO()
    Image.new("RGB", (8, 12), "teal").save(buf, "PNG")
    return buf.getvalue()


def request(url=URL):
    return SimpleNamespace(
        request=SimpleNamespace(resource_type="image", url=url),
        fetch=AsyncMock(side_effect=OSError("connect ECONNREFUSED 127.0.0.1")),
        fulfill=AsyncMock(),
        abort=AsyncMock(),
    )


def cache_file(tmp_path):
    path = (
        tmp_path / "public_assets" / (hashlib.sha256(URL.encode()).hexdigest() + ".bin")
    )
    path.parent.mkdir(exist_ok=True)
    return path


@pytest.mark.anyio
async def test_proxy_refused_retries_static_art_and_caches_result(tmp_path):
    renderer = Renderer(tmp_path, proxy_url=PROXY)
    image = png()
    calls = []

    def respond(req):
        calls.append(str(req.url))
        assert not {"authorization", "cookie", "proxy-authorization"} & set(req.headers)
        return httpx.Response(200, content=image, headers={"content-type": "image/png"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    renderer._game_images.client = client
    route = request()
    try:
        await renderer._cached_image_route(route)
        route.fulfill.assert_awaited_once_with(body=image, content_type="image/png")
        assert calls == [URL]
        route.fetch.reset_mock()
        await Renderer(tmp_path)._cached_image_route(route)
        route.fetch.assert_not_awaited()
        assert route.fulfill.await_count == 2
    finally:
        await renderer.close()
    assert client.is_closed


@pytest.mark.anyio
@pytest.mark.parametrize(
    "proxy,url",
    [
        ("http://proxy.example:7890", URL),
        ("http://user@localhost:7890", URL),
        (PROXY, "https://example.org/album/1.png"),
        (PROXY, URL + "?private=value"),
        (PROXY, URL.replace("/skin/", "/../")),
        (PROXY, URL.replace("jsdelivr.net/", "jsdelivr.net.example/")),
    ],
)
async def test_no_direct_fallback_outside_static_assets(proxy, url):
    images = GameImages(proxy)
    images._direct = AsyncMock()
    assert await images.fetch(request(url), [url], []) is None
    images._direct.assert_not_awaited()


@pytest.mark.anyio
async def test_proxy_http_denial_does_not_trigger_direct_retry():
    images = GameImages(PROXY)
    images._direct = AsyncMock()
    route = request()
    route.fetch = AsyncMock(return_value=SimpleNamespace(status=403, headers={}))
    assert await images.fetch(route, [URL], []) is None
    images._direct.assert_not_awaited()


@pytest.mark.anyio
async def test_stale_cache_survives_failures_without_becoming_fresh(tmp_path):
    path = cache_file(tmp_path)
    picture = png()
    path.write_bytes(b"image/png\n" + picture)
    stale = int(time.time() - 9 * 86400)
    os.utime(path, (stale, stale))
    renderer = Renderer(tmp_path)
    route = request()
    await renderer._cached_image_route(route)
    assert route.fetch.await_count > 0
    assert int(path.stat().st_mtime) == stale
    assert URL not in renderer._image_cache
    route.fetch.reset_mock()
    await renderer._cached_image_route(route)
    route.fetch.assert_not_awaited()
    assert route.fulfill.await_count == 2
    route.fulfill.assert_awaited_with(body=picture, content_type="image/png")
    route.abort.assert_not_awaited()


@pytest.mark.anyio
async def test_negative_cache_does_not_hide_repaired_image(tmp_path):
    path = cache_file(tmp_path)
    path.with_suffix(".failed").touch()
    path.write_bytes(b"image/png\n" + png())
    route = request()
    await Renderer(tmp_path)._cached_image_route(route)
    route.fetch.assert_not_awaited()
    route.fulfill.assert_awaited_once()


@pytest.mark.anyio
async def test_corrupt_cache_and_fake_image_are_not_served(tmp_path):
    path = cache_file(tmp_path)
    path.write_bytes(b"image/png\n<html>error</html>")
    route = request()
    route.fetch = AsyncMock(
        return_value=SimpleNamespace(
            status=200,
            headers={"content-type": "image/png"},
            body=AsyncMock(return_value=b"bad"),
        )
    )
    await Renderer(tmp_path)._cached_image_route(route)
    assert route.fetch.await_count >= 1
    route.fulfill.assert_not_awaited()
    route.abort.assert_awaited_once()
    assert not verified(png()[:15])


@pytest.mark.anyio
async def test_skill_icon_uses_known_layout_without_index(tmp_path):
    url = "https://torappu.prts.wiki/assets/skill_icon/skill_icon_skchr_crow_1.png"
    urls = await Renderer(tmp_path)._public_image_candidates(url, request(url))
    assert any("@main/skill/skill_icon_skchr_crow_1.png" in u for u in urls)
    assert all(game_image(u) for u in urls)


def test_note_alternatives_match_the_same_operator():
    data = {
        "status": {
            "secretary": {"charId": "char_421_crow", "skinId": "char_421_crow@x#1"}
        }
    }
    sec = build_note_context(data, secretary_mode="skin")["secretary"]
    assert game_image(sec["portrait"]) and "%23" in sec["portrait"]
    assert sec["backup_portrait"].endswith("/char_portrait/char_421_crow_1.png")
    assert sec["backup_avatar"].endswith("/char_avatar/char_421_crow.png")
    empty = build_note_context({})["secretary"]
    assert not empty["backup_avatar"] and not empty["backup_portrait"]
