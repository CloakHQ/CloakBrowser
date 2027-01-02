"""Unit tests for GeoIP-based timezone/locale detection."""

from unittest.mock import MagicMock, patch
import threading
import time

import pytest

from cloakbrowser.browser import maybe_resolve_geoip
from cloakbrowser.geoip import (
    COUNTRY_LOCALE_MAP,
    DEFAULT_GEOIP_TIMEOUT_SECONDS,
    _is_private_ip,
    _resolve_exit_ip,
    _resolve_proxy_ip,
)


# ---------------------------------------------------------------------------
# _resolve_proxy_ip
# ---------------------------------------------------------------------------


def test_resolve_literal_ipv4():
    assert _resolve_proxy_ip("http://10.0.0.5:8888") == "10.0.0.5"


def test_resolve_literal_ipv4_with_auth():
    assert _resolve_proxy_ip("http://user:pass@10.0.0.5:8888") == "10.0.0.5"


def test_resolve_literal_ipv6():
    ip = _resolve_proxy_ip("http://[::1]:8888")
    assert ip == "::1"


def test_resolve_hostname():
    """DNS resolution of a known hostname should return an IP."""
    ip = _resolve_proxy_ip("http://localhost:8888")
    assert ip is not None
    assert ip in ("127.0.0.1", "::1")


def test_resolve_invalid_url():
    assert _resolve_proxy_ip("not-a-url") is None


def test_resolve_empty():
    assert _resolve_proxy_ip("") is None


# ---------------------------------------------------------------------------
# COUNTRY_LOCALE_MAP
# ---------------------------------------------------------------------------


def test_locale_map_has_common_countries():
    for code in ("US", "GB", "DE", "FR", "JP", "BR", "IL", "RU"):
        assert code in COUNTRY_LOCALE_MAP, f"Missing {code}"


def test_resolve_geo_seychelles_exit_gets_locale():
    """GeoLite2 places some datacenter exits in Seychelles (issue #591)."""
    resp = MagicMock()
    resp.location.time_zone = "Indian/Mahe"
    resp.country.iso_code = "SC"
    reader = MagicMock()
    reader.return_value.__enter__.return_value.city.return_value = resp
    mock_geoip2 = type("module", (), {"database": type("db", (), {"Reader": reader})})()
    with patch.dict("sys.modules", {"geoip2": mock_geoip2, "geoip2.database": mock_geoip2.database}):
        with patch("cloakbrowser.geoip._ensure_geoip_db", return_value=object()):
            with patch("cloakbrowser.geoip._resolve_exit_ip", return_value="178.20.213.254"):
                from cloakbrowser.geoip import resolve_proxy_geo_with_ip
                assert resolve_proxy_geo_with_ip("http://10.0.0.5:8888") == (
                    "Indian/Mahe", "en-SC", "178.20.213.254",
                )


def test_locale_map_values_are_bcp47():
    """All locales should be language-REGION format."""
    for code, locale in COUNTRY_LOCALE_MAP.items():
        parts = locale.split("-")
        assert len(parts) == 2, f"{code}: {locale} not language-REGION"
        assert parts[0].islower(), f"{code}: language part should be lowercase"
        assert parts[1].isupper(), f"{code}: region part should be uppercase"


# ---------------------------------------------------------------------------
# resolve_proxy_geo fallbacks
# ---------------------------------------------------------------------------


def test_default_geoip_timeout_is_twenty_seconds():
    assert DEFAULT_GEOIP_TIMEOUT_SECONDS == 20.0


def test_resolve_geo_raises_when_geoip2_missing():
    """Should raise ImportError with install instructions when geoip2 not installed."""
    with patch.dict("sys.modules", {"geoip2": None, "geoip2.database": None}):
        from importlib import reload
        import cloakbrowser.geoip as geoip_mod
        reload(geoip_mod)
        with pytest.raises(ImportError, match=r"pip install 'cloakbrowser\[geoip\]'"):
            geoip_mod.resolve_proxy_geo("http://10.0.0.5:8888")
        # Restore
        reload(geoip_mod)


def test_resolve_geo_raises_when_exit_ip_missing():
    """Requested GeoIP must fail instead of launching without resolved values."""
    mock_geoip2 = type("module", (), {"database": type("db", (), {"Reader": None})})()
    with patch.dict("sys.modules", {"geoip2": mock_geoip2, "geoip2.database": mock_geoip2.database}):
        with patch("cloakbrowser.geoip._ensure_geoip_db", return_value=object()):
            with patch("cloakbrowser.geoip._resolve_exit_ip", return_value=None):
                from cloakbrowser.geoip import resolve_proxy_geo
                with pytest.raises(RuntimeError, match="could not discover the egress IP"):
                    resolve_proxy_geo(None)


def test_resolve_geo_does_not_fall_back_to_a_private_proxy_address():
    """A local forwarding proxy is not the exit: report the egress failure instead."""
    mock_geoip2 = type("module", (), {"database": type("db", (), {"Reader": None})})()
    with patch.dict("sys.modules", {"geoip2": mock_geoip2, "geoip2.database": mock_geoip2.database}):
        with patch("cloakbrowser.geoip._ensure_geoip_db", return_value=object()):
            with patch("cloakbrowser.geoip._resolve_exit_ip", return_value=None):
                from cloakbrowser.geoip import resolve_proxy_geo
                with pytest.raises(RuntimeError, match="could not discover the egress IP"):
                    resolve_proxy_geo("http://127.0.0.1:8080")


def test_resolve_geo_still_falls_back_to_a_public_proxy_address():
    """A public proxy host is still a usable guess when exit discovery fails."""
    resp = MagicMock()
    resp.location.time_zone = "Europe/Berlin"
    resp.country.iso_code = "DE"
    reader = MagicMock()
    reader.return_value.__enter__.return_value.city.return_value = resp
    mock_geoip2 = type("module", (), {"database": type("db", (), {"Reader": reader})})()
    with patch.dict("sys.modules", {"geoip2": mock_geoip2, "geoip2.database": mock_geoip2.database}):
        with patch("cloakbrowser.geoip._ensure_geoip_db", return_value=object()):
            with patch("cloakbrowser.geoip._resolve_exit_ip", return_value=None):
                from cloakbrowser.geoip import resolve_proxy_geo_with_ip
                assert resolve_proxy_geo_with_ip("http://5.6.7.8:8080") == (
                    "Europe/Berlin", "de-DE", "5.6.7.8",
                )


def test_resolve_geo_raises_when_db_missing():
    """A database failure must abort requested GeoIP resolution."""
    mock_geoip2 = type("module", (), {"database": type("db", (), {"Reader": None})})()
    with patch.dict("sys.modules", {"geoip2": mock_geoip2, "geoip2.database": mock_geoip2.database}):
        with patch("cloakbrowser.geoip._ensure_geoip_db", return_value=None):
            with patch("cloakbrowser.geoip._resolve_exit_ip", return_value="9.8.7.6"):
                from cloakbrowser.geoip import resolve_proxy_geo_with_ip
                with pytest.raises(RuntimeError, match="database is unavailable"):
                    resolve_proxy_geo_with_ip("http://10.0.0.5:8888")


def test_resolve_geo_unmapped_country_falls_back_to_en_us():
    """A country missing from COUNTRY_LOCALE_MAP must not abort the launch (#591)."""
    resp = MagicMock()
    resp.location.time_zone = "Indian/Mahe"
    resp.country.iso_code = "XX"
    reader = MagicMock()
    reader.return_value.__enter__.return_value.city.return_value = resp
    mock_geoip2 = type("module", (), {"database": type("db", (), {"Reader": reader})})()
    with patch.dict("sys.modules", {"geoip2": mock_geoip2, "geoip2.database": mock_geoip2.database}):
        with patch("cloakbrowser.geoip._ensure_geoip_db", return_value=object()):
            with patch("cloakbrowser.geoip._resolve_exit_ip", return_value="9.8.7.6"):
                from cloakbrowser.geoip import resolve_proxy_geo_with_ip
                assert resolve_proxy_geo_with_ip("http://10.0.0.5:8888") == (
                    "Indian/Mahe", "en-US", "9.8.7.6",
                )


def test_resolve_geo_raises_when_lookup_fails():
    """A corrupt or unreadable database must abort requested GeoIP resolution."""
    reader = MagicMock(side_effect=ValueError("corrupt database"))
    mock_geoip2 = type("module", (), {"database": type("db", (), {"Reader": reader})})()
    with patch.dict("sys.modules", {"geoip2": mock_geoip2, "geoip2.database": mock_geoip2.database}):
        with patch("cloakbrowser.geoip._ensure_geoip_db", return_value=object()):
            with patch("cloakbrowser.geoip._resolve_exit_ip", return_value="9.8.7.6"):
                from cloakbrowser.geoip import resolve_proxy_geo_with_ip
                with pytest.raises(RuntimeError, match="corrupt database"):
                    resolve_proxy_geo_with_ip("http://10.0.0.5:8888")


# ---------------------------------------------------------------------------
# _resolve_exit_ip direct (no-proxy) fetch
# ---------------------------------------------------------------------------


def test_resolve_exit_ip_no_proxy_fetches_directly(monkeypatch):
    """No proxy → echo services queried directly (proxy=None)."""
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(var, raising=False)
        monkeypatch.delenv(var.lower(), raising=False)
    resp = MagicMock()
    resp.text = "5.6.7.8"
    resp.raise_for_status = MagicMock()
    with patch("httpx.get", return_value=resp) as mock_get:
        ip = _resolve_exit_ip(None)
    assert ip == "5.6.7.8"
    # httpx.get called with proxy=None (direct), not through a proxy
    assert mock_get.call_args.kwargs.get("proxy") is None


# ---------------------------------------------------------------------------
# maybe_resolve_geoip (browser.py helper)
# ---------------------------------------------------------------------------


def test_maybe_resolve_skips_when_geoip_false():
    tz, loc, ip = maybe_resolve_geoip(False, "http://proxy:8080", None, None)
    assert tz is None
    assert loc is None
    assert ip is None


def test_maybe_resolve_no_proxy_uses_machine_ip():
    """With no proxy, geoip resolves the machine's own public IP for tz/locale."""
    with patch(
        "cloakbrowser.geoip.resolve_proxy_geo_with_ip",
        return_value=("Europe/Berlin", "de-DE", "5.6.7.8"),
    ) as m:
        tz, loc, ip = maybe_resolve_geoip(True, None, None, None)
    # Called with proxy_url=None → echo services resolve machine IP
    m.assert_called_once_with(None)
    assert tz == "Europe/Berlin"
    assert loc == "de-DE"
    assert ip == "5.6.7.8"  # drives --fingerprint-webrtc-ip


def test_maybe_resolve_no_proxy_both_explicit_skips_ip():
    """No proxy + explicit tz/locale → skip the exit-IP fetch entirely.

    With no proxy the WebRTC IP would just be the real connection IP the site
    already sees (a no-op), so we don't make a third-party echo call.
    """
    with patch(
        "cloakbrowser.geoip.resolve_proxy_exit_ip", return_value="5.6.7.8"
    ) as m:
        tz, loc, ip = maybe_resolve_geoip(True, None, "Europe/Berlin", "de-DE")
    m.assert_not_called()
    assert tz == "Europe/Berlin"
    assert loc == "de-DE"
    assert ip is None


def test_maybe_resolve_skips_when_both_explicit():
    """Explicit values should still resolve exit IP for WebRTC."""
    with patch("cloakbrowser.geoip._resolve_exit_ip", return_value="1.2.3.4"):
        tz, loc, ip = maybe_resolve_geoip(True, "http://proxy:8080", "Europe/Berlin", "de-DE")
    assert tz == "Europe/Berlin"
    assert loc == "de-DE"
    assert ip == "1.2.3.4"


def test_maybe_resolve_fills_missing_timezone():
    """When only locale is explicit, geoip should fill timezone."""
    with patch("cloakbrowser.geoip.resolve_proxy_geo_with_ip", return_value=("America/New_York", "en-US", "1.2.3.4")):
        tz, loc, ip = maybe_resolve_geoip(True, "http://proxy:8080", None, "fr-FR")
        assert tz == "America/New_York"
        assert loc == "fr-FR"  # Explicit wins


def test_maybe_resolve_fills_missing_locale():
    """When only timezone is explicit, geoip should fill locale."""
    with patch("cloakbrowser.geoip.resolve_proxy_geo_with_ip", return_value=("America/New_York", "en-US", "1.2.3.4")):
        tz, loc, ip = maybe_resolve_geoip(True, "http://proxy:8080", "Asia/Tokyo", None)
        assert tz == "Asia/Tokyo"  # Explicit wins
        assert loc == "en-US"


def test_maybe_resolve_fills_both():
    """When neither is set, geoip should fill both."""
    with patch("cloakbrowser.geoip.resolve_proxy_geo_with_ip", return_value=("Europe/Berlin", "de-DE", "5.6.7.8")):
        tz, loc, ip = maybe_resolve_geoip(True, "http://proxy:8080", None, None)
        assert tz == "Europe/Berlin"
        assert loc == "de-DE"
        assert ip == "5.6.7.8"


def test_maybe_resolve_raw_timezone_flag_wins_over_geoip():
    """A raw --fingerprint-timezone in args counts as explicit; geoip must not clobber it."""
    with patch(
        "cloakbrowser.geoip.resolve_proxy_geo_with_ip",
        return_value=("Europe/Berlin", "de-DE", "5.6.7.8"),
    ):
        tz, loc, ip = maybe_resolve_geoip(
            True, "http://proxy:8080", None, None,
            ["--fingerprint-timezone=Asia/Tokyo"],
        )
    assert tz == "Asia/Tokyo"  # user's raw flag survives
    assert loc == "de-DE"  # not raw-flagged → geoip fills it
    assert ip == "5.6.7.8"


def test_maybe_resolve_raw_lang_flag_wins_over_geoip():
    """A raw --lang in args counts as explicit locale; geoip must not clobber it."""
    with patch(
        "cloakbrowser.geoip.resolve_proxy_geo_with_ip",
        return_value=("Europe/Berlin", "de-DE", "5.6.7.8"),
    ):
        tz, loc, ip = maybe_resolve_geoip(
            True, "http://proxy:8080", None, None, ["--lang=fr-FR"],
        )
    assert tz == "Europe/Berlin"  # not raw-flagged → geoip fills it
    assert loc == "fr-FR"  # user's raw flag survives


def test_maybe_resolve_raw_flags_both_skip_geo_lookup():
    """Both tz+locale raw-flagged → treated as fully explicit, only exit IP resolved."""
    with patch("cloakbrowser.geoip.resolve_proxy_geo_with_ip") as geo, patch(
        "cloakbrowser.geoip._resolve_exit_ip", return_value="1.2.3.4"
    ):
        tz, loc, ip = maybe_resolve_geoip(
            True, "http://proxy:8080", None, None,
            ["--fingerprint-timezone=Asia/Tokyo", "--fingerprint-locale=ja-JP"],
        )
    geo.assert_not_called()
    assert tz == "Asia/Tokyo"
    assert loc == "ja-JP"
    assert ip == "1.2.3.4"


def test_maybe_resolve_param_beats_raw_flag():
    """An explicit timezone= param takes precedence over a differing raw flag."""
    with patch("cloakbrowser.geoip._resolve_exit_ip", return_value="1.2.3.4"), patch(
        "cloakbrowser.geoip.resolve_proxy_geo_with_ip",
        return_value=("Europe/Berlin", "de-DE", "5.6.7.8"),
    ):
        tz, loc, ip = maybe_resolve_geoip(
            True, "http://proxy:8080", "America/New_York", None,
            ["--fingerprint-timezone=Asia/Tokyo"],
        )
    assert tz == "America/New_York"  # param wins over raw flag
    assert loc == "de-DE"


def test_maybe_resolve_geoip_timeout_aborts_launch(monkeypatch):
    """A stalled requested GeoIP lookup should fail within its timeout budget."""
    mock_geoip2 = type("module", (), {"database": type("db", (), {"Reader": None})})()
    monkeypatch.setenv("CLOAKBROWSER_GEOIP_TIMEOUT_SECONDS", "0.05")
    with patch.dict("sys.modules", {"geoip2": mock_geoip2, "geoip2.database": mock_geoip2.database}):
        with patch("cloakbrowser.geoip._ensure_geoip_db", return_value=object()):
            start = time.monotonic()
            with pytest.raises(RuntimeError, match="GeoIP resolution"):
                maybe_resolve_geoip(True, "http://203.0.113.10:8080", None, "fr-FR")
            elapsed = time.monotonic() - start

    assert elapsed < 0.5


def test_maybe_resolve_geoip_rejects_incomplete_result():
    """A partial result must not silently leave Chromium defaults in use."""
    with patch(
        "cloakbrowser.geoip.resolve_proxy_geo_with_ip",
        return_value=("Europe/Berlin", None, "5.6.7.8"),
    ):
        with pytest.raises(RuntimeError, match="could not determine locale"):
            maybe_resolve_geoip(True, "http://proxy:8080", None, None)


# ---------------------------------------------------------------------------
# _is_private_ip
# ---------------------------------------------------------------------------


def test_private_ip_loopback():
    assert _is_private_ip("127.0.0.1") is True


def test_private_ip_rfc1918():
    assert _is_private_ip("192.168.1.1") is True
    assert _is_private_ip("10.0.0.1") is True
    assert _is_private_ip("172.16.0.1") is True


def test_private_ip_cgnat_and_ula():
    # Tailscale/CGNAT and IPv6 ULA are not routable exits either
    assert _is_private_ip("100.100.1.1") is True
    assert _is_private_ip("fd00::1") is True


def test_private_ip_public():
    assert _is_private_ip("8.8.8.8") is False
    assert _is_private_ip("8.8.8.8") is False


# ---------------------------------------------------------------------------
# GeoIP DB download: atomic replace + concurrency guard (issue #458)
# ---------------------------------------------------------------------------


def test_download_overwrites_existing_db(tmp_path):
    """os.replace must overwrite a pre-existing DB (Windows rename would fail)."""
    from cloakbrowser import geoip

    dest = tmp_path / "GeoLite2-City.mmdb"
    dest.write_bytes(b"old")

    def fake_stream(*_a, **_k):
        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def raise_for_status(self):
                pass

            headers = {"content-length": "3"}

            def iter_bytes(self, chunk_size=0):
                yield b"new"

        return _Resp()

    with patch("httpx.stream", fake_stream):
        geoip._download_geoip_db(dest)

    assert dest.read_bytes() == b"new"


def test_ensure_db_downloads_once_under_concurrency(tmp_path):
    """Concurrent first-use launches must trigger only one download."""
    from cloakbrowser import geoip

    dest = tmp_path / "GeoLite2-City.mmdb"
    calls = []
    barrier = threading.Barrier(5)

    def fake_download(path):
        calls.append(path)
        time.sleep(0.05)  # hold the lock so others queue behind it
        path.write_bytes(b"db")

    with patch.object(geoip, "_get_geoip_dir", return_value=tmp_path), patch.object(
        geoip, "_download_geoip_db", side_effect=fake_download
    ):
        results = []

        def worker():
            barrier.wait()
            results.append(geoip._ensure_geoip_db())

        threads = [threading.Thread(target=worker) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert len(calls) == 1  # only one thread actually downloaded
    assert all(r == dest for r in results)


def test_download_geoip_db_closes_temp_fd_and_cleans_up_on_http_error(tmp_path):
    """HTTP failure before writing must still close the temp fd and remove the .tmp file."""
    import os
    import tempfile
    from pathlib import Path
    from cloakbrowser import geoip

    dest = tmp_path / "GeoLite2-City.mmdb"
    opened = []
    real_mkstemp = tempfile.mkstemp

    def tracking_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        opened.append((fd, Path(name)))
        return fd, name

    with (
        patch.object(geoip.tempfile, "mkstemp", side_effect=tracking_mkstemp),
        patch("httpx.stream", side_effect=RuntimeError("connect failed")),
    ):
        with pytest.raises(RuntimeError, match="connect failed"):
            geoip._download_geoip_db(dest)

    assert len(opened) == 1
    fd, tmp_file = opened[0]
    try:
        with pytest.raises(OSError):
            os.fstat(fd)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    assert not tmp_file.exists()


# ---------------------------------------------------------------------------
# Timeout parsing and Content-Length resilience
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw_value", ["-5", "-0.1", "nan", "inf", "abc"])
def test_get_geoip_timeout_seconds_rejects_invalid_and_negative_values(
    monkeypatch, caplog, raw_value
):
    """Negative and non-finite timeouts must warn and fall back to the default."""
    from cloakbrowser.geoip import _get_geoip_timeout_seconds

    monkeypatch.setenv("CLOAKBROWSER_GEOIP_TIMEOUT_SECONDS", raw_value)
    with caplog.at_level("WARNING", logger="cloakbrowser"):
        timeout = _get_geoip_timeout_seconds()

    assert timeout == DEFAULT_GEOIP_TIMEOUT_SECONDS
    assert "Invalid CLOAKBROWSER_GEOIP_TIMEOUT_SECONDS" in caplog.text


def test_get_geoip_timeout_seconds_preserves_zero_and_positive_values(monkeypatch):
    """Zero explicitly disables the overall deadline; positive values pass through."""
    from cloakbrowser.geoip import _get_geoip_timeout_seconds

    monkeypatch.setenv("CLOAKBROWSER_GEOIP_TIMEOUT_SECONDS", "0")
    assert _get_geoip_timeout_seconds() == 0.0

    monkeypatch.setenv("CLOAKBROWSER_GEOIP_TIMEOUT_SECONDS", "7.5")
    assert _get_geoip_timeout_seconds() == 7.5


@pytest.mark.parametrize("content_length", ["", "invalid", "100, 100", "-1"])
def test_download_geoip_db_tolerates_malformed_content_length(tmp_path, content_length):
    """Non-numeric or negative Content-Length headers must not abort the download."""
    from cloakbrowser import geoip

    dest = tmp_path / "GeoLite2-City.mmdb"

    def fake_stream(*_a, **_k):
        class _Resp:
            headers = {"content-length": content_length}

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def raise_for_status(self):
                pass

            def iter_bytes(self, chunk_size=0):
                yield b"geoip-db-bytes"

        return _Resp()

    with patch("httpx.stream", fake_stream):
        geoip._download_geoip_db(dest)

    assert dest.read_bytes() == b"geoip-db-bytes"