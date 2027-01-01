"""Start-up navigation, error pages and renderer crashes of ChromiumKiosk (no browser needed)."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import chromium_kiosk as ck

DASHBOARD = "http://localhost:8123/lovelace/0"


def _kiosk(monkeypatch):
    monkeypatch.setenv("HA_URL", "http://localhost:8123")
    monkeypatch.setenv("HA_DASHBOARD", "lovelace/0")
    monkeypatch.setenv("HA_USERNAME", "user")
    monkeypatch.setenv("HA_PASSWORD", "secret")
    return ck.ChromiumKiosk()


def test_chromium_starts_blank(monkeypatch):
    args = _kiosk(monkeypatch)._build_args("hardware")
    assert "--app=about:blank" in args
    assert not any(DASHBOARD in a for a in args)


def test_first_page_is_loaded_only_after_handlers_are_registered(monkeypatch):
    kiosk = _kiosk(monkeypatch)
    calls = []
    conn = MagicMock()
    conn.on = lambda event, _handler: calls.append(event)

    async def send(method, params=None, **_kwargs):
        calls.append((method, (params or {}).get("url")))
        return {}

    conn.send = send
    monkeypatch.setattr(ck.CDPConnection, "connect", AsyncMock(return_value=conn))
    monkeypatch.setattr(ck.ChromiumKiosk, "get_gpu_info", AsyncMock(return_value=None))
    asyncio.run(kiosk._connect_cdp())

    navigate = calls.index(("Page.navigate", DASHBOARD))
    assert calls.index("Page.frameNavigated") < navigate
    assert calls.index("Inspector.targetCrashed") < navigate


def test_error_page_is_retried_until_a_real_page_is_shown(monkeypatch):
    monkeypatch.setattr(ck, "ERROR_PAGE_RETRY_INTERVAL", 0.01)
    kiosk = _kiosk(monkeypatch)
    kiosk.conn = AsyncMock()

    async def run():
        kiosk._on_frame_navigated({"frame": {"url": "chrome-error://chromewebdata/", "unreachableUrl": DASHBOARD}})
        assert kiosk._current_url == DASHBOARD  # Not replaced by the error page's own URL
        await asyncio.sleep(0.05)
        kiosk._on_frame_navigated({"frame": {"url": DASHBOARD}})
        retries = kiosk.conn.send.await_count
        await asyncio.sleep(0.05)
        return retries

    retries = asyncio.run(run())
    assert retries >= 2
    kiosk.conn.send.assert_awaited_with("Page.navigate", {"url": DASHBOARD})
    assert kiosk.conn.send.await_count == retries  # Stopped once the dashboard is back


def test_unreachable_server_does_not_restart_the_browser(monkeypatch):
    kiosk = _kiosk(monkeypatch)
    for _ in range(ck.MAX_LOAD_FAILURES + 1):
        kiosk._on_loading_failed({"type": "Document", "errorText": "net::ERR_CONNECTION_REFUSED"})
    assert kiosk._consecutive_failures == 0


def test_renderer_crash_restarts_the_browser(monkeypatch):
    kiosk = _kiosk(monkeypatch)
    kiosk._restart_browser = AsyncMock()

    async def run():
        kiosk._on_target_crashed({})
        await asyncio.sleep(0)

    asyncio.run(run())
    kiosk._restart_browser.assert_awaited_once()


def test_renderer_crash_is_ignored_while_stopping(monkeypatch):
    kiosk = _kiosk(monkeypatch)
    kiosk._stopping = True
    kiosk._restart_browser = AsyncMock()
    kiosk._on_target_crashed({})
    kiosk._restart_browser.assert_not_called()
