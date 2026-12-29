"""Lighthouse: cały ruch Chromium przechodzi przez proxy filtrujące (SSRF i DNS rebinding)."""

from __future__ import annotations

import importlib.util
import socket
import sys
from pathlib import Path

import pytest
from tests.test_browser_ssrf import _getaddrinfo
from tests.test_guard_proxy import ScriptedDns
from tests.web import LocalSite, html_page

from audyt_stron.core.net.security import NetworkPolicy
from audyt_stron.core.perf.lighthouse import LighthouseRunner
from audyt_stron.core.perf.models import FormFactor
from audyt_stron.core.perf.processes import pid_alive
from audyt_stron.core.perf.tools import LighthouseTools, find_chromium

FAKE_TOOLS = Path(__file__).parent / "fake_tools"


def fake_tools() -> LighthouseTools:
    return LighthouseTools(
        node=sys.executable,
        node_version="test",
        cli=str(FAKE_TOOLS / "fake_lighthouse.py"),
        lighthouse_version="13.5.0",
        chrome=str(FAKE_TOOLS / "fake_chrome.py"),
        chrome_version="test",
    )


def test_lighthouse_chromium_is_started_behind_the_filtering_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args_file = tmp_path / "chrome-args.txt"
    monkeypatch.setenv("FAKE_CHROME_ARGS", str(args_file))
    monkeypatch.setenv("FAKE_LH_MODE", "ok")
    monkeypatch.setenv("FAKE_LH_ARGS", str(tmp_path / "args.jsonl"))
    dns = ScriptedDns({"example.com": [["93.184.216.34"]]})
    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo(dns))
    runner = LighthouseRunner(
        fake_tools(),
        policy=NetworkPolicy(),
        chrome_command=[sys.executable, str(FAKE_TOOLS / "fake_chrome.py")],
    )
    with runner:
        runner.run("https://example.com/", FormFactor.MOBILE)
        proxy = runner._proxy
        assert proxy is not None and proxy.port
        port = proxy.port
        flags = args_file.read_text(encoding="utf-8").splitlines()
        assert f"--proxy-server=socks5://127.0.0.1:{port}" in flags
        assert "--proxy-bypass-list=<-loopback>" in flags
        assert any(flag.startswith("--host-resolver-rules=MAP * ~NOTFOUND") for flag in flags)
        assert "--no-sandbox" not in flags
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            pass  # proxy działa, dopóki działa Chromium
        pids = set(runner.pids)
    assert runner._proxy is None
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
        pass
    assert [pid for pid in pids if pid_alive(pid)] == []


TOOLS = LighthouseTools.detect()


@pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None
    or find_chromium() is None
    or not TOOLS.available,
    reason="Lighthouse/Chromium nie jest zainstalowany",
)
def test_lighthouse_with_dns_rebinding_never_reaches_local_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dns = ScriptedDns({"rebind.example.com": [["8.8.8.8"], ["127.0.0.1"]]})
    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo(dns))
    with LocalSite({"/": html_page("Tajne")}) as secret:
        port = secret.server.server_address[1]
        runner = LighthouseRunner(TOOLS, policy=NetworkPolicy(), timeout_s=60)
        with runner:
            run = runner.run(f"http://rebind.example.com:{port}/", FormFactor.DESKTOP)
        assert not run.ok
        assert secret.requests == []
