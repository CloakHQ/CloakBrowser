"""Unit tests for config.py — platform detection, paths, stealth args."""

import os
from unittest.mock import patch

import pytest

from cloakbrowser.config import (
    get_archive_ext,
    get_archive_name,
    get_binary_path,
    get_cache_dir,
    get_default_stealth_args,
    get_platform_tag,
    normalize_requested_version,
)


# ---------------------------------------------------------------------------
# Platform-specific binary paths
# ---------------------------------------------------------------------------


class TestGetBinaryPath:
    def test_linux(self):
        with patch("cloakbrowser.config.platform.system", return_value="Linux"):
            path = get_binary_path("145.0.0.0")
            assert str(path).endswith("chromium-145.0.0.0-pro/chrome")

    def test_darwin(self):
        with patch("cloakbrowser.config.platform.system", return_value="Darwin"):
            path = get_binary_path("145.0.0.0")
            assert str(path).endswith(
                "chromium-145.0.0.0-pro/Chromium.app/Contents/MacOS/Chromium"
            )

    def test_windows(self):
        with patch("cloakbrowser.config.platform.system", return_value="Windows"):
            path = get_binary_path("145.0.0.0")
            assert str(path).endswith("chromium-145.0.0.0-pro/chrome.exe")


# ---------------------------------------------------------------------------
# Archive extension and name
# ---------------------------------------------------------------------------


class TestArchive:
    def test_ext_windows(self):
        with patch("cloakbrowser.config.platform.system", return_value="Windows"):
            assert get_archive_ext() == ".zip"

    def test_ext_unix(self):
        for system in ("Linux", "Darwin"):
            with patch("cloakbrowser.config.platform.system", return_value=system):
                assert get_archive_ext() == ".tar.gz"

    def test_archive_name(self):
        tag = get_platform_tag()
        ext = get_archive_ext()
        assert get_archive_name() == f"cloakbrowser-{tag}{ext}"

    def test_archive_name_custom_tag(self):
        name = get_archive_name("linux-x64")
        assert "cloakbrowser-linux-x64" in name


# ---------------------------------------------------------------------------
# Version pin
# ---------------------------------------------------------------------------


class TestVersionPin:
    def test_explicit_wins_over_env(self):
        with patch.dict(os.environ, {"CLOAKBROWSER_VERSION": "146.0.0.0"}):
            assert normalize_requested_version("148.0.7778.215.2") == "148.0.7778.215.2"

    def test_reads_env(self):
        with patch.dict(os.environ, {"CLOAKBROWSER_VERSION": "148.0.7778.215.2"}):
            assert normalize_requested_version() == "148.0.7778.215.2"

    def test_rejects_path_traversal(self):
        with pytest.raises(ValueError, match="Invalid browser version pin"):
            normalize_requested_version("../../148.0.7778.215.2")

    def test_rejects_non_ascii_digits(self):
        # Parity with JS (ASCII-only \d). Unicode digits must be rejected so the
        # same input behaves identically across Python / JS / .NET.
        with pytest.raises(ValueError, match="Invalid browser version pin"):
            normalize_requested_version("١٤٦.0.7680.177")


# ---------------------------------------------------------------------------
# Cache directory
# ---------------------------------------------------------------------------


class TestCacheDir:
    def test_default_path(self):
        with patch.dict(os.environ, {}, clear=False):
            # Remove override if set
            env = os.environ.copy()
            env.pop("CLOAKBROWSER_CACHE_DIR", None)
            with patch.dict(os.environ, env, clear=True):
                path = get_cache_dir()
                assert str(path).endswith(".cloakbrowser")

    def test_env_override(self, tmp_path):
        with patch.dict(os.environ, {"CLOAKBROWSER_CACHE_DIR": str(tmp_path)}):
            assert get_cache_dir() == tmp_path


# ---------------------------------------------------------------------------
# Platform tag
# ---------------------------------------------------------------------------


class TestPlatformTag:
    def test_unsupported_raises(self):
        with patch("cloakbrowser.config.platform.system", return_value="FreeBSD"):
            with patch("cloakbrowser.config.platform.machine", return_value="x86_64"):
                with pytest.raises(RuntimeError, match="Unsupported platform"):
                    get_platform_tag()


# ---------------------------------------------------------------------------
# Stealth args
# ---------------------------------------------------------------------------


class TestStealthArgs:
    def test_seed_uniqueness(self):
        """Two calls should produce different fingerprint seeds."""
        args1 = get_default_stealth_args()
        args2 = get_default_stealth_args()
        seed1 = [a for a in args1 if a.startswith("--fingerprint=")][0]
        seed2 = [a for a in args2 if a.startswith("--fingerprint=")][0]
        # Seeds are random 10000-99999 — extremely unlikely to collide
        assert seed1 != seed2

    def test_macos_profile(self):
        with patch("cloakbrowser.config.platform.system", return_value="Darwin"):
            args = get_default_stealth_args()
            assert "--fingerprint-platform=macos" in args
            # GPU flags removed — binary auto-generates from seed + platform
            assert not any("fingerprint-gpu-vendor" in a for a in args)
            assert not any("fingerprint-gpu-renderer" in a for a in args)

    def test_linux_windows_profile(self):
        with patch("cloakbrowser.config.platform.system", return_value="Linux"):
            args = get_default_stealth_args()
            assert "--fingerprint-platform=windows" in args
            # GPU flags removed — binary auto-generates from seed + platform
            assert not any("fingerprint-gpu-vendor" in a for a in args)
            assert not any("fingerprint-gpu-renderer" in a for a in args)


# ---------------------------------------------------------------------------
# NO_PROXY with bracketed IPv6 (httpx can't parse it)
# ---------------------------------------------------------------------------

# Exact value from a sandbox VM that crashed `cloakbrowser login`.
SANDBOX_NO_PROXY = (
    "localhost,127.0.0.1,::1,[::1],198.19.0.1,198.19.0.2,"
    "fd8b:4f84:7d32:99::1,[fd8b:4f84:7d32:99::1],fd8b:4f84:7d32:99::2,[fd8b:4f84:7d32:99::2]"
)


class TestHttpxEnvKwargs:
    @pytest.fixture(autouse=True)
    def _clean_proxy_env(self, monkeypatch):
        for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR"):
            monkeypatch.delenv(var, raising=False)
            monkeypatch.delenv(var.lower(), raising=False)

    def test_clean_env_adds_nothing(self, monkeypatch):
        from cloakbrowser.config import httpx_env_kwargs

        monkeypatch.setenv("HTTPS_PROXY", "http://proxy:3128")
        monkeypatch.setenv("NO_PROXY", "localhost,::1")
        assert httpx_env_kwargs("https://cloakbrowser.dev/api/x") == {}

    def test_bracketed_ipv6_routes_via_stdlib(self, monkeypatch):
        import httpx

        from cloakbrowser.config import httpx_env_kwargs

        monkeypatch.setenv("HTTPS_PROXY", "http://user:pass@proxy:3128")
        monkeypatch.setenv("NO_PROXY", SANDBOX_NO_PROXY)
        monkeypatch.setenv("no_proxy", SANDBOX_NO_PROXY)
        with pytest.raises(httpx.InvalidURL):
            httpx.Client()  # the upstream bug this works around

        kw = httpx_env_kwargs("https://cloakbrowser.dev/api/x")
        assert kw == {"proxy": "http://user:pass@proxy:3128"}
        httpx.Client(**kw).close()

        kw = httpx_env_kwargs("https://198.19.0.1/x")  # in NO_PROXY: direct
        assert kw == {"trust_env": False}
        httpx.Client(**kw).close()
        assert os.environ["NO_PROXY"] == SANDBOX_NO_PROXY  # user's env untouched

    def test_bracketed_ipv6_with_schemeless_proxy(self, monkeypatch):
        import httpx

        from cloakbrowser.config import httpx_env_kwargs

        monkeypatch.setenv("HTTPS_PROXY", "proxy.corp:3128")
        monkeypatch.setenv("NO_PROXY", "localhost,[::1]")
        kw = httpx_env_kwargs("https://cloakbrowser.dev/api/x")
        assert kw == {"proxy": "http://proxy.corp:3128"}
        httpx.Client(**kw).close()

    def test_bracketed_ipv6_without_proxy_keeps_ca_env(self, monkeypatch):
        import certifi
        import httpx

        from cloakbrowser.config import httpx_env_kwargs

        monkeypatch.setenv("NO_PROXY", "[::1]")
        monkeypatch.setenv("SSL_CERT_FILE", certifi.where())
        kw = httpx_env_kwargs("https://cloakbrowser.dev/api/x")
        assert kw["trust_env"] is False and kw["verify"] is not None
        httpx.Client(**kw).close()
