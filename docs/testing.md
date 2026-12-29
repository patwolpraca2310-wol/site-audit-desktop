# Testing, continuous integration and Windows build

## Prepare a fresh environment

Use Windows 10/11, Python 3.12 (the tested interpreter), Node.js 22.19+ and a short path. In Command Prompt run `scripts\setup_env.bat` and `scripts\install_tools.bat`. Python and Node tools are restored inside the project. Build-only dependencies are in `requirements-build.txt`; tools used only by CI and maintainers (Bandit, pip-audit) are in `requirements-ci.txt`; Pillow, needed only by the optional `scripts/build_icons.py`, is deliberately in no requirements file (see the header of that script).

Run the automated suite from the repository root in PowerShell:

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) 'tools\ms-playwright'
$env:QT_QPA_PLATFORM = 'offscreen'
$env:QT_QPA_FONTDIR = 'C:/Windows/Fonts'
$env:AUDYT_STRON_PUBLIC_AI_SMOKE = '0'
$env:AUDYT_STRON_PUBLIC_PAGESPEED_KEY = ''
.venv\Scripts\python.exe -m pytest -ra
.venv\Scripts\python.exe -m ruff check src tests scripts
.venv\Scripts\python.exe -m ruff format --check src tests scripts
.venv\Scripts\python.exe -m pyrefly check --python-interpreter-path .venv\Scripts\python.exe
```

Pyrefly needs to know the interpreter that has the dependencies installed. The repository no longer hard-codes `.venv/Scripts/python.exe` in `pyproject.toml` (in a fresh checkout without that path it reported hundreds of false "missing import" errors), so pass `--python-interpreter-path` or run it from an activated environment.

Chromium-dependent tests skip when Chromium is missing and are explicit about it. In a checkout without Chromium roughly a hundred tests are skipped; run `python -m playwright install chromium` (with `PLAYWRIGHT_BROWSERS_PATH` as above) for the complete suite.

## What the suite does and does not do

The suite covers HTTP/HTML and site audits, browser rendering, crawler scope and limits, SSRF and URL credential handling, the Chromium network guard, scoring and assessment, performance, axe-core, UX, the interface (Qt offscreen), history and migrations, comparisons, AI providers, credentials, context, workflow and disclosure, and HTML/PDF reports.

- **No real network.** `tests/netguard.py`, installed by an autouse fixture in `tests/conftest.py`, allows loopback and IP literals only. Names under `.invalid`, `.test` and `.example` resolve to "not found"; `example.com`, `.net` and `.org` resolve to a synthetic address and connections are refused; any other attempt fails the test, even if the code under test swallowed the error. A test that checks the block itself uses the marker `allow_blocked_network`. `AUDYT_STRON_PUBLIC_TEST_ALLOW_NETWORK=1` lifts the guard for manual checks only.
- **No real credentials, no real user data.** The credential store is in memory for every test; `%LOCALAPPDATA%` and `%APPDATA%` are redirected to a temporary folder for the whole session. The native Credential Manager round trip uses one temporary unique target and removes it.
- **No real AI.** Providers are exercised against a local fake transport. Real-provider smoke tests are individually gated by an environment variable and are skipped. Synthetic keys are assembled at run time by `tests/fake_secrets.py`, so the repository contains no key-shaped literal.
- **Sample addresses** use reserved names (`example.com`, `*.example`).
- Local loopback servers (`tests/web.py`, `tests/lab_site.py`) stand in for websites. Chromium and Lighthouse tests run against them.
- **Large loopback responses are paced.** On some Windows machines (observed with third-party antivirus filtering loopback traffic) a Python server that writes a response of roughly 64 KB or more in one burst loses the tail of the transfer and the client waits about 19 seconds for a connection reset, whatever HTTP library is used. `tests/web.py` therefore sends bodies of 32 KB or more in 8 KB pieces with a 1 ms pause, and `tests/test_loopback_large_response.py` guards this. The application code and the assertions are unchanged.

## Continuous integration

`.github/workflows/ci.yml` defines four jobs on `windows-latest` with Python 3.12 and Node 22: code quality (Ruff, Pyrefly, Bandit), the full test suite with Chromium, dependency audit (`pip-audit`, `npm audit`) and secret scan (Gitleaks, binary checksum verified). It needs no private keys. **Status: the workflow passed in two consecutive runs of the same commit on GitHub-hosted runners (a push run and a manual `workflow_dispatch` run): all four jobs succeeded, and the test job reported 1496 passed and 8 skipped (about 11 and 13 minutes). Later runs after further code commits also passed all four jobs; the latest confirmed run (`e3514ba`, which added seven tests in total since the first two runs) reported 1503 passed and 8 skipped (about 9 minutes).** The first run of an earlier commit failed in one test, the shortcut test described below; the other three jobs passed. The scheduled weekly run has not been observed yet. The GitHub-owned actions are pinned to commit SHAs (the tag is kept in a comment, Dependabot proposes updates), the workflow permission is `contents: read`, and checkouts do not keep the token (`persist-credentials: false`). The Bandit step fails only on high-severity findings and keeps the full JSON report as an artifact. `.github/dependabot.yml` proposes one grouped version-update pull request per ecosystem (pip, npm, GitHub Actions) once a month and merges nothing; Dependabot alerts and security updates are repository settings and are not affected. Each such pull request runs the full Windows CI, so grouping also limits CI usage.

### Shortcut script and Unicode paths

`packaging/windows/create_shortcut.ps1` writes and reads the shortcut through `IShellLinkW` (Unicode). The earlier version used the `WScript.Shell` COM object, which goes through the ANSI code page: on the CI runner (code page 1252) Polish letters in the path were replaced by their nearest ASCII letters and the existing test `test_shortcut_script_creates_link_without_touching_others` failed. The test is unchanged; its reader now uses `IShellLinkW` as well. Two tests were added for a path outside any ANSI code page (Cyrillic, CJK, Polish), one in Windows PowerShell 5.1 and one in PowerShell 7 (skipped when `pwsh` is not installed). `scripts/release_acceptance.py` still reads shortcuts with `WScript.Shell`; it is a maintainer tool for a Polish-locale machine.

## Dashboard and history

The Dashboard counts "problems" as findings with status `error` or `warning` (the scoring is unchanged); findings that could not be verified are not counted. The counters are stored with each snapshot (schema version 4; the migration is idempotent, backs the database up first and fills older rows from their saved snapshot). The Dashboard refreshes after an audit is saved, after a deletion and when it is opened again.

## Build and smoke-test the portable executable

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-build.txt
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) 'tools\ms-playwright'
.venv\Scripts\python.exe scripts/build_windows.py --relocate
```

The script creates `dist/Audytowanie Stron/Audytowanie Stron.exe` and `_internal/`. It verifies version metadata, resources, the browser and Lighthouse layout, runs a secret-pattern scan and checks that test modules are absent. The normal smoke test uses isolated data and credentials and a synthetic local website. `--relocate` also starts a copied bundle from a path with spaces and Polish characters. The EXE is unsigned and is **not** prepared for public distribution (see [docs/dependencies.md](dependencies.md)). No EXE belongs in the source repository.

```powershell
$env:AUDYT_STRON_PUBLIC_BUILD_TESTS = '1'
.venv\Scripts\python.exe -m pytest tests/test_packaging.py -ra
Remove-Item Env:AUDYT_STRON_PUBLIC_BUILD_TESTS
```

The optional installer needs an independently installed Inno Setup 6 compiler (`scripts/build_installer.py`); it was never built or tested in the release audit.

**Warning:** `scripts/release_acceptance.py` and `scripts/release_uia.ps1` act on the current user's desktop and shortcuts. They are maintainer tools for a dedicated machine; do not run them without reading them.

## Demonstration

`examples/demo-page.html` is a fictional local HTML fixture. Select the HTML code audit, paste its contents, choose all categories and **Bez analizy AI**. The supplied HTML/PDF documents and snapshot are real outputs of this offline fixture; the performance category is unavailable because it is a markup-only audit. Screenshots were captured from the running application with an empty credential store and a history that contains only this fictional audit.
