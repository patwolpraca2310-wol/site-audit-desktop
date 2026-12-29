"""Lokalny Lighthouse (Node.js) uruchamiany na Chromium z Playwright.

Chromium startuje raz na całą analizę (``--remote-debugging-port``), a Lighthouse łączy się
z nim przez port – dzięki temu kolejne pomiary nie uruchamiają przeglądarki od nowa, a oba
procesy (Chromium i Node.js) należą do obiektów zadań ``ManagedProcess``: anulowanie, limit
czasu i zamknięcie programu kończą całe drzewa procesów. Błędy konfiguracji (brak Node.js,
Lighthouse albo Chromium) i błędy pomiaru trafiają do ``LabRun.error`` – nie są ukrywane.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path

from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.net.guard_proxy import GuardProxy, chromium_proxy_flags
from audyt_stron.core.net.security import (
    BlockedUrlError,
    NetworkPolicy,
    check_url_allowed,
    resolve_allowed,
)
from audyt_stron.core.perf.lighthouse_report import ReportError, parse_report
from audyt_stron.core.perf.models import FormFactor, LabRun, PerfSource
from audyt_stron.core.perf.processes import ManagedProcess
from audyt_stron.core.perf.tools import LighthouseTools

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 150.0
CHROME_START_TIMEOUT_S = 30.0
MAX_WAIT_FOR_LOAD_MS = 45_000
POLL_S = 0.1
#: Pomijane audyty o dużym rozmiarze, których wynik nie jest potrzebny (zrzuty ekranu).
SKIPPED_AUDITS = "screenshot-thumbnails,final-screenshot,script-treemap-data,full-page-screenshot"
CHROME_FLAGS = (
    "--headless=new",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-component-extensions-with-background-pages",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-client-side-phishing-detection",
    "--disable-sync",
    "--disable-default-apps",
    "--disable-domain-reliability",
    "--metrics-recording-only",
    "--mute-audio",
    "--password-store=basic",
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
    "--disable-features=Translate,OptimizationHints,MediaRouter,DialMediaRouteProvider,"
    "CalculateNativeWinOcclusion,InterestFeedContentSuggestions,AutofillServerCommunication",
)
#: Wzorce adresów lokalnych i prywatnych blokowane w Lighthouse jako druga warstwa ochrony SSRF
#: (literalne adresy w zasobach strony). Nazwy domen wskazujące na adresy prywatne oraz DNS
#: rebinding blokuje proxy filtrujące (``GuardProxy``), przez które przechodzi cały ruch Chromium.
PRIVATE_URL_PATTERNS = (
    "*://localhost*",
    "*://127.*",
    "*://0.0.0.0*",
    "*://10.*",
    "*://192.168.*",
    "*://169.254.*",
    *(f"*://172.{second}.*" for second in range(16, 32)),
    "*://[::1]*",
    "*://[fc*",
    "*://[fd*",
    "*://[fe80:*",
)


class LighthouseError(Exception):
    """Błąd uruchomienia narzędzia z komunikatem dla użytkownika."""


def _remove_dir(path: Path) -> None:
    for attempt in range(5):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.2 * (attempt + 1))  # pliki profilu bywają chwilę zablokowane
    shutil.rmtree(path, ignore_errors=True)


class ChromeInstance:
    """Chromium bez okna z portem debugowania – jedna instancja na całą analizę."""

    def __init__(
        self,
        chrome: str | Sequence[str],
        *,
        cancel: CancelToken | None = None,
        start_timeout_s: float = CHROME_START_TIMEOUT_S,
        name: str = "Chromium (Lighthouse)",
        profile_prefix: str = "audyt-lh-chrome-",
        extra_flags: Sequence[str] = (),
    ) -> None:
        self.name = name
        self.profile = Path(tempfile.mkdtemp(prefix=profile_prefix))
        args = [
            *([chrome] if isinstance(chrome, str) else chrome),
            "--remote-debugging-port=0",
            "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={self.profile}",
            *CHROME_FLAGS,
            *extra_flags,
            "about:blank",
        ]
        try:
            self.process = ManagedProcess(args, name=name)
        except BaseException:
            _remove_dir(self.profile)  # np. brak pliku Chromium – profil nie może zostać w %TEMP%
            raise
        try:
            self.port = self._wait_for_port(cancel, start_timeout_s)
        except BaseException:
            self.close()
            raise
        log.info("%s gotowy (port %d)", name, self.port)

    def _wait_for_port(self, cancel: CancelToken | None, timeout_s: float) -> int:
        marker = self.profile / "DevToolsActivePort"
        deadline = time.monotonic() + timeout_s
        while True:
            if cancel is not None and cancel.cancelled:
                raise AuditCancelled()
            code = self.process.poll()
            if code is not None:
                raise LighthouseError(f"Chromium zakończył działanie tuż po starcie (kod {code}).")
            if marker.exists():
                try:
                    first = marker.read_text(encoding="utf-8").splitlines()[0].strip()
                    if first.isdigit():
                        return int(first)
                except (OSError, IndexError):
                    pass
            if time.monotonic() > deadline:
                raise LighthouseError(
                    f"Chromium nie uruchomił się w ciągu {timeout_s:g} s (brak portu debugowania)."
                )
            time.sleep(0.05)

    @property
    def alive(self) -> bool:
        return self.process.poll() is None

    def known_pids(self) -> set[int]:
        return self.process.known_pids()

    def close(self) -> None:
        self.process.terminate()
        _remove_dir(self.profile)


class LighthouseRunner:
    """Pomiary Lighthouse (Mobile/Desktop) kolejnych stron na jednej instancji Chromium."""

    def __init__(
        self,
        tools: LighthouseTools,
        *,
        policy: NetworkPolicy | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        locale: str = "pl",
        report_dir: Path | None = None,
        chrome_command: Sequence[str] | None = None,
    ) -> None:
        self.tools = tools
        self.chrome_command = chrome_command  # zamiennik polecenia Chromium (testy)
        self.policy = policy or NetworkPolicy.from_environment()
        self.timeout_s = timeout_s
        self.locale = locale
        self.report_dir = report_dir  # zachowanie surowych raportów (diagnostyka, testy)
        self._chrome: ChromeInstance | None = None
        self._proxy: GuardProxy | None = None  # proxy filtrujące ruch Chromium (SSRF, rebinding)
        self.pids: set[int] = set()  # wszystkie uruchomione procesy (diagnostyka i testy)

    def __enter__(self) -> LighthouseRunner:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._chrome is not None:
            self.pids |= self._chrome.known_pids()
            self._chrome.close()
            self._chrome = None
        if self._proxy is not None:
            self._proxy.stop()
            self._proxy = None

    def _ensure_chrome(self, cancel: CancelToken | None) -> ChromeInstance:
        if self._chrome is not None and not self._chrome.alive:
            log.warning("Chromium dla Lighthouse przestał działać – ponowne uruchomienie")
            self.close()
        if self._chrome is None:
            assert self.tools.chrome is not None
            self._proxy = GuardProxy(self.policy).start()
            try:
                self._chrome = ChromeInstance(
                    self.chrome_command or self.tools.chrome,
                    cancel=cancel,
                    extra_flags=chromium_proxy_flags(self._proxy.port),
                )
            except BaseException:
                self._proxy.stop()
                self._proxy = None
                raise
            self.pids |= self._chrome.known_pids()
        return self._chrome

    def _error(self, url: str, form_factor: FormFactor, message: str, code: str) -> LabRun:
        return LabRun(
            url=url,
            form_factor=form_factor,
            source=PerfSource.LIGHTHOUSE,
            error=message,
            error_code=code,
            lighthouse_version=self.tools.lighthouse_version,
        )

    def _blocked(self, url: str) -> str | None:
        try:
            parts = check_url_allowed(url, self.policy)
            resolve_allowed(parts.hostname or "", parts.port or 443, self.policy)
        except BlockedUrlError as error:
            return str(error)
        except OSError:
            return "Nie można odnaleźć serwera strony."
        return None

    def command(self, url: str, form_factor: FormFactor, port: int, output: Path) -> list[str]:
        assert self.tools.node is not None and self.tools.cli is not None
        args = [
            self.tools.node,
            self.tools.cli,
            url,
            f"--port={port}",
            "--hostname=127.0.0.1",
            "--output=json",
            f"--output-path={output}",
            "--only-categories=performance",
            f"--locale={self.locale}",
            "--quiet",
            f"--max-wait-for-load={MAX_WAIT_FOR_LOAD_MS}",
            f"--skip-audits={SKIPPED_AUDITS}",
        ]
        if form_factor is FormFactor.DESKTOP:
            args.append("--preset=desktop")
        if not self.policy.allow_private_networks:
            args.extend(f"--blocked-url-patterns={pattern}" for pattern in PRIVATE_URL_PATTERNS)
        return args

    def run(self, url: str, form_factor: FormFactor, cancel: CancelToken | None = None) -> LabRun:
        """Jeden pomiar; anulowanie zgłasza ``AuditCancelled`` (procesy są już zamknięte)."""
        if not self.tools.available:
            return self._error(url, form_factor, self.tools.description, "TOOLS_MISSING")
        blocked = self._blocked(url)
        if blocked:
            return self._error(url, form_factor, blocked, "BLOCKED")
        started = time.monotonic()
        try:
            chrome = self._ensure_chrome(cancel)
        except LighthouseError as error:
            log.warning("Lighthouse: %s", error)
            return self._error(url, form_factor, str(error), "CHROME")
        workdir = Path(tempfile.mkdtemp(prefix="audyt-lh-"))
        output = workdir / "report.json"
        stderr_path = workdir / "stderr.txt"
        env = dict(os.environ, TMP=str(workdir), TEMP=str(workdir))
        log.info("Lighthouse %s: %s", form_factor.label, url)
        try:
            with stderr_path.open("wb") as stderr:
                process = ManagedProcess(
                    self.command(url, form_factor, chrome.port, output),
                    env=env,
                    cwd=workdir,
                    stderr=stderr,
                    name="Lighthouse (Node.js)",
                )
                try:
                    code = self._wait(process, url, form_factor, cancel, started)
                finally:
                    self.pids |= process.known_pids()
                    process.terminate()
            elapsed = time.monotonic() - started
            if code is None:
                self.close()  # Chromium mógł zostać w niespójnym stanie – nowy przy kolejnym
                log.warning(
                    "Lighthouse %s: przekroczono limit czasu dla %s", form_factor.label, url
                )
                return self._error(
                    url,
                    form_factor,
                    f"Przekroczono limit czasu pomiaru Lighthouse ({self.timeout_s:g} s).",
                    "TIMEOUT",
                )
            return self._result(url, form_factor, code, output, stderr_path, elapsed)
        finally:
            _remove_dir(workdir)

    def _wait(
        self,
        process: ManagedProcess,
        url: str,
        form_factor: FormFactor,
        cancel: CancelToken | None,
        started: float,
    ) -> int | None:
        deadline = started + self.timeout_s
        while True:
            code = process.poll()
            if code is not None:
                return code
            self.pids |= set(process.tree_pids())
            if cancel is not None and cancel.cancelled:
                log.info("Lighthouse %s anulowany: %s", form_factor.label, url)
                process.terminate()
                self.close()
                raise AuditCancelled()
            if time.monotonic() > deadline:
                process.terminate()
                return None
            if cancel is not None:
                cancel.wait(POLL_S)
            else:
                time.sleep(POLL_S)

    def _result(
        self,
        url: str,
        form_factor: FormFactor,
        code: int,
        output: Path,
        stderr_path: Path,
        elapsed: float,
    ) -> LabRun:
        if not output.exists():
            tail = _stderr_tail(stderr_path)
            log.warning("Lighthouse %s: kod %d, brak raportu. %s", form_factor.label, code, tail)
            detail = f": {tail}" if tail else "."
            return self._error(
                url, form_factor, f"Lighthouse zakończył się błędem (kod {code}){detail}", "EXIT"
            )
        try:
            text = output.read_text(encoding="utf-8")
            if self.report_dir is not None:
                self.report_dir.mkdir(parents=True, exist_ok=True)
                (self.report_dir / f"lighthouse-{form_factor.value}.json").write_text(
                    text, encoding="utf-8"
                )
            report = json.loads(text)
            run = parse_report(report, form_factor, requested_url=url, duration_s=elapsed)
        except (OSError, ValueError, ReportError) as error:
            log.warning("Nie udało się odczytać raportu Lighthouse dla %s", url, exc_info=error)
            return self._error(
                url,
                form_factor,
                f"Nie udało się odczytać raportu Lighthouse ({type(error).__name__}).",
                "PARSE",
            )
        if code != 0 and run.ok:
            log.info("Lighthouse %s: kod %d, ale raport jest kompletny", form_factor.label, code)
        if run.ok:
            log.info(
                "Lighthouse %s: %s – wynik %s, %.1f s",
                form_factor.label,
                url,
                run.score,
                elapsed,
            )
        else:
            log.warning("Lighthouse %s: %s – %s", form_factor.label, url, run.error)
        return run


def _stderr_tail(path: Path, limit: int = 400) -> str:
    """Ostatni istotny wiersz błędu Node.js (bez śladu stosu)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    meaningful = [line for line in lines if not line.startswith("at ")]
    for line in reversed(meaningful):
        if "error" in line.lower() or "błąd" in line.lower():
            return line[:limit]
    return meaningful[-1][:limit] if meaningful else ""
