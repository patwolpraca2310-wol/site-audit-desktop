# Audytowanie Stron

[![CI](https://github.com/patwolpraca2310-wol/site-audit-desktop/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/patwolpraca2310-wol/site-audit-desktop/actions/workflows/ci.yml)

**Version 2.8.0 · Windows desktop application · Source code preview**

A desktop application that automates website audits: it crawls a site, runs technical, SEO, accessibility and UX checks, measures performance with Lighthouse, scores the findings deterministically, keeps an immutable local history and produces HTML and PDF reports. Optional AI models (Gemini, DeepSeek) interpret the saved results using the user's own API key. The user interface and the generated reports are in Polish; this documentation is in English.

> **Status of this repository.** This is a source-code preview published for viewing. **All rights are reserved** and no open-source licence is granted (see [Licensing](#licensing)); third-party components keep their own licences. No executable or installer is distributed. The project was **built with AI coding agents** (see [How this project was built](#how-this-project-was-built)). It is not certified, not independently penetration-tested and has not been used in production; see [Known limitations](#known-limitations). The GitHub Actions workflow passed in two consecutive runs of the same commit on GitHub-hosted runners (see [Testing and quality assurance](#testing-and-quality-assurance)).

![Audit results from an offline demonstration](docs/screenshots/02-audit-result.png)

## Why this exists

A website audit usually means stitching several tools together (a crawler, Lighthouse, axe-core, spreadsheets), reconciling their different outputs and then writing the report by hand. Audytowanie Stron puts the whole path into one local workflow:

- **One run, one result.** Fetching, crawling, rule checks, browser measurements and accessibility analysis feed a single deterministic assessment with priorities (P1 to P4), evidence and quick wins.
- **Comparable over time.** Every audit is stored as an immutable snapshot, so "before" and "after" can be compared instead of remembered.
- **A deliverable, not just a score.** Findings become a standalone HTML report, a PDF and a short sales report that can be handed to a client.
- **Safe to point at hostile input.** The tool fetches addresses typed by the user and renders untrusted pages, so network access is guarded at connection time (see [Security and privacy](#security-and-privacy)).
- **AI as an option, not a dependency.** Scores and findings are computed by the application. AI only interprets saved results, with the user's own key and a visible description of the data sent.

## Highlights

- **Deterministic scoring with evidence.** Categories, P1 to P4 priorities and the score derivation are computed by rules, not by a model, and the application shows how each score was derived.
- **Connection-time SSRF and DNS-rebinding protection** for both the HTTP client and Chromium (a local SOCKS5 proxy checks every resolved address and connects to the validated one).
- **Local-first.** HTML, URL and whole-site audits, accessibility, UX, Lighthouse, history, comparison and reports all work without any API key or paid service.
- **Integrations behind clean interfaces:** Gemini and DeepSeek for interpretation, Google PageSpeed Insights (off by default), local Lighthouse and axe-core, Chromium through Playwright, Windows Credential Manager for keys.
- **Immutable, checksummed SQLite snapshots** with schema migrations and a before/after comparison.
- **Large automated test suite** that runs offline: 1503 passing tests on GitHub-hosted Windows runners (see [Testing and quality assurance](#testing-and-quality-assurance)), plus Ruff, Pyrefly, Bandit, Gitleaks, TruffleHog, pip-audit and npm audit runs before publication.
- **Honest documentation:** data flows, residual risks, third-party licences and open questions are written down in [docs/](docs/).

## What the application does

| Capability | Business use |
| --- | --- |
| Single URL, whole-site crawl and pasted HTML audits | Diagnose individual pages, review a site before a redesign, or check markup offline. |
| SEO and technical checks | Find indexability, metadata, links, structure, security-header and other technical issues. |
| Performance | Collect local Lighthouse mobile/desktop measurements and optionally request Google PageSpeed Insights and available CrUX field metrics. |
| Accessibility and UX | Detect common markup and automated axe-core findings, identify usability and conversion opportunities and record manual verification needs. |
| Deterministic scoring and priorities | Summarise findings by category and P1 to P4 priority, show evidence and quick wins, and plan fixes. |
| Local history and comparison | Save immutable audit snapshots in SQLite and compare before/after results. |
| Reporting | Generate standalone HTML and PDF audit reports, comparison reports and concise sales reports. |
| Optional AI | Interpret existing audit or comparison results with Gemini or DeepSeek using the user's own API key. |
| JavaScript rendering and page source | Choose automatic, always-render or HTTP-only mode and inspect retrieved source. |

AI is an interpretation layer. Audit rules, scoring, priorities and evidence are computed by the application. Automated checks have limited coverage and results should be reviewed in context, especially accessibility and UX.

### What works without any API key

Everything except the two optional online integrations works without a key and without any paid service: HTML, URL and whole-site audits, SEO, technical, accessibility and UX checks, local Lighthouse performance measurements, scoring, history, comparison and all reports. Choose **Bez analizy AI** (Without AI analysis) in a new audit to skip AI. Only the AI interpretation (Gemini, DeepSeek) needs a key, and PageSpeed Insights works without a key within Google's anonymous limits. Pasted-HTML audits need no network and no browser.

## Business use cases

These are the situations the features are designed for; they describe intended use, not references or customers.

- **Agency or freelancer pre-sales:** audit a prospect's public site, hand over the short sales report and keep the full report for the engagement.
- **Pre-relaunch review:** crawl a whole site before a redesign or migration to list indexability, metadata, link and structure problems by priority.
- **Release gate for a web team:** audit a staging site (private networks are an explicit opt-in) and compare the result with the previous snapshot.
- **Accessibility triage:** run axe-core on representative pages and record what still needs manual verification.
- **Progress reporting:** show a client the before/after comparison of two saved audits.
- **Offline markup check:** audit pasted HTML with no network and no browser.

## Architecture overview

Python orchestrates audits, evaluates rules, stores immutable SQLite snapshots and builds reports; PySide6 renders the interface; Lighthouse, axe-core and Chromium run as separate local processes; AI and PageSpeed are optional REST clients.

```mermaid
flowchart TD
  UI[PySide6 views] --> Runner[Audit runner]
  Runner --> Input[URL, site or HTML input]
  Input --> Fetch[Guarded HTTP and browser fetching]
  Fetch --> Rules[HTML parsing and deterministic rules]
  Rules --> Lab[Lighthouse, axe-core, UX, optional PageSpeed]
  Lab --> Score[Scoring and priorities]
  Score --> Store[(SQLite immutable snapshots)]
  Store --> Report[HTML and PDF reports]
  Store --> Compare[Before and after comparison]
  Store --> AI[Optional AI interpretation]
```

The source layout, the audit pipeline, the external interfaces and the isolation rules are in [docs/architecture.md](docs/architecture.md).

## Security and privacy

The application fetches addresses supplied by the user and renders hostile pages, so network access is guarded:

- Only `http` and `https`; URLs with embedded credentials are rejected.
- Loopback, private, link-local, reserved and other non-public addresses are refused by default, including IPv6 forms that embed an IPv4 address.
- Plain HTTP fetching connects to the very IP address that was validated, which defeats DNS rebinding.
- Chromium (JavaScript rendering and Lighthouse) never resolves or connects by itself. It is started with a local SOCKS5 proxy (`core/net/guard_proxy.py`) that resolves each name, checks **every** returned address and connects to that exact address. A validation that is only performed once before navigation would not stop rebinding, redirects or sub-resources, which is why the check is enforced at connection time.
- The Chromium sandbox is on. Disabling it requires the explicit variable `AUDYT_STRON_PUBLIC_UNSAFE_NO_SANDBOX=1`.
- PDF export loads local HTML only, with scripts disabled and every network request blocked.
- Allowing private networks (for example to audit a local development site) is an explicit opt-in: `AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK=1`.
- Your API keys exist only in Windows Credential Manager. No key is shipped with the application, and the application has no telemetry and no automatic update check.

**Reporting a vulnerability:** please use GitHub's private vulnerability reporting (Security tab, "Report a vulnerability"), not a public issue; see [SECURITY.md](SECURITY.md).

Details, residual risks and the verification performed are in [docs/security.md](docs/security.md). This is a description of the measures taken and checked by the project's own tests and scans. It is **not** a certification or a guarantee, and no independent penetration test has been done.

### Data sent to external services

| Service | When | What is sent | Key needed | Cost |
| --- | --- | --- | --- | --- |
| Audited websites | Every URL or site audit | Ordinary HTTP(S) requests from your computer; no cookies and no credentials | No | None |
| Gemini or DeepSeek | Only if you pick a model **and** have saved a key; once per audit or comparison | A condensed summary of the saved result (see below) | Yes, your own | Billed by the provider to your account |
| Google PageSpeed Insights | Only if you enable it (off by default) | The target URL and strategy | Optional | Normally none within Google's limits |
| Google services contacted by Chrome | While Lighthouse measures a page | Chrome's own background traffic (updates, accounts, notifications, search); the application sends no audit data there | No | None |

- **AI payload.** Target address and site name, scores and counters, a selection of the most important findings (title, description, recommendation, up to three example URLs each), addresses of the most important pages, performance metrics and, for comparisons, the earlier audit. Findings can contain short excerpts of the audited page, such as a title or heading. **Not sent:** API keys, cookies, tokens, local paths, full HTML or page content, logs and the history database; secret-like values are masked before sending. The interface states this before an AI model is used. The provider processes the request under its own terms (DeepSeek is a provider outside the EU). Do not use it for sites or data you are not allowed to share with a third party.
- **Chrome and Lighthouse.** Lighthouse runs a local Chrome. Besides the audited page, that Chrome may contact Google services on its own. This traffic passes through the same network guard, the interface says so next to the Lighthouse options in **Nowy audyt**, and the application does not put any audit result or key into it. Choose **Bez Lighthouse** to avoid it.
- **Setup time.** Installing the tools downloads packages from PyPI, the npm registry and the Playwright download server. The optional GitHub Actions workflow downloads the same packages on GitHub-hosted runners.

## Testing and quality assurance

- **Automated tests:** 1503 tests pass on GitHub-hosted `windows-latest` runners in a clean checkout (latest confirmed run: commit `e3514ba`, about 9 minutes; two earlier consecutive runs of commit `66aa5d8` passed 1496 tests before seven tests were added; 8 more are skipped on purpose: manual tests with real AI keys and tests of a built executable). Before the shortcut fix described in [docs/testing.md](docs/testing.md), a clean local installation built only from the files of this repository passed 1493 tests. Unit, integration, security, UI and report tests use synthetic data, a local web server, an in-memory credential store and a network guard that allows loopback traffic only. They never call an AI provider, PageSpeed or a real website.
- **Static analysis:** Ruff (lint and format) and Pyrefly (types) report no problems. Bandit reports no high or medium findings; the SQL-building warnings are explained next to the code and covered by an injection test.
- **Dependency and secret scanning:** pip-audit and `npm audit` report no known vulnerabilities in the project's requirements files and in `tools/node/package-lock.json`, Gitleaks and TruffleHog (run locally, offline) report no secrets. The only known advisory concerns Pillow, which is an optional dependency of one maintainer script and is not part of the application or of any requirements file (see [docs/security.md](docs/security.md)).
- **Continuous integration:** `.github/workflows/ci.yml` (quality, tests, dependency audit, secret scan; actions pinned by commit) passed in two consecutive runs of the same commit on GitHub-hosted runners (a push run and a manual run) and again after the next code commit. All four jobs were green each time. The weekly scheduled run has not been observed yet, and two runs do not show long-term stability.
- **What this does not prove:** passing tests show that the checked behaviour works on the tested Windows 11 and Python 3.12 setup. They do not prove the absence of defects, and the application has not been used in production.

Run the tests yourself as described in [Development](#development) and [docs/testing.md](docs/testing.md).

## How this project was built

This project was built with **AI coding agents**.

- The application code, tests and documentation were produced and revised in sessions with AI coding assistants. This README makes no claim about which lines, if any, were written by hand, and no claim about the personal share of the repository owner in the code.
- The preparation of this public release was done as a series of agent-assisted tasks with **Claude Code** (Anthropic): an independent audit of the code and release, fixes, additional tests, repeated security scans, documentation and the replacement of the interface icons. Their results were checked by running the test suite and the scanners listed above.
- The application logo is an image generated with an **AI image model** (ChatGPT). The PNG carries an embedded C2PA Content Credentials manifest recording this; see [docs/dependencies.md](docs/dependencies.md).
- The interface icons are the open-source [Lucide](https://lucide.dev) set (ISC licence), documented in `src/audyt_stron/resources/icons/PROVENANCE.md`.

A reviewer should therefore judge the project by what can be inspected here: the code, the tests, the scan results and the written limitations.

## Requirements

- Windows 10/11, 64-bit (the application uses Windows Credential Manager for keys).
- Python **3.12** (the tested version; `pyproject.toml` still declares `>=3.10`, see [Known limitations](#known-limitations)).
- Node.js **22.19+** for local Lighthouse and axe-core.
- Chromium, installed by Playwright into the project (about 700 MiB on disk) for JavaScript rendering, Lighthouse and PDF export.
- Internet access to install dependencies and to audit external websites.

## Installation

Open Command Prompt in the repository directory:

```bat
scripts\setup_env.bat
scripts\install_tools.bat
scripts\run_app.bat
```

1. `setup_env.bat` creates `.venv` and installs the pinned development dependencies from `requirements-dev.txt`.
2. `install_tools.bat` restores Lighthouse and axe-core with `npm ci` (versions pinned by `tools/node/package-lock.json`), refreshes the bundled axe-core copy and downloads Chromium into `tools\ms-playwright`.
3. `run_app.bat` starts the application. The installed GUI command is `audyt-stron-public`.

Minimal runtime setup, enough for pasted-HTML and plain HTTP audits:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

Browser-dependent capabilities become available after the tools are installed; **Ustawienia** (Settings) reports anything that is missing. Choose a short project path (Windows path limits affect Chromium and Node). After moving the folder, recreate `.venv` and rerun the same commands.

## Configuring your own API keys

No key is shipped and no key is needed for the deterministic features. To use AI interpretation:

1. Open **Ustawienia → AI i API**.
2. Create a key at [Google AI Studio](https://aistudio.google.com/) (Gemini) or at the [DeepSeek platform](https://platform.deepseek.com/).
3. Paste it into the matching field and choose **Zapisz klucz**. The key is stored only in Windows Credential Manager (targets `AudytowanieStronPublic/AI/Gemini` and `AudytowanieStronPublic/AI/DeepSeek`); the interface shows a masked status. Keys are never written to settings, history, reports or logs.
4. Pick a default model in Settings or a model for a single audit in **Nowy audyt**. The connection test checks the key and model; the separate generation test sends a fixed one-word prompt and may consume a small amount of your quota.

For the optional PageSpeed Insights integration, set your own Google API key in the environment of the launching terminal instead of putting it in a file:

```powershell
$psi = Read-Host 'Your PageSpeed Insights API key' -AsSecureString
$env:AUDYT_STRON_PUBLIC_PAGESPEED_KEY = [System.Net.NetworkCredential]::new('', $psi).Password
.venv\Scripts\python.exe main.py
Remove-Item Env:AUDYT_STRON_PUBLIC_PAGESPEED_KEY
```

## Development

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) 'tools\ms-playwright'
$env:QT_QPA_PLATFORM = 'offscreen'
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m ruff check src tests scripts
.venv\Scripts\python.exe -m ruff format --check src tests scripts
.venv\Scripts\python.exe -m pyrefly check --python-interpreter-path .venv\Scripts\python.exe
```

See [docs/testing.md](docs/testing.md) for the full procedure, the continuous-integration workflow in `.github/workflows/ci.yml` and the Windows build. `scripts/build_icons.py` (regenerates the application icon sizes) needs Pillow, which is deliberately in no requirements file; the header of the script explains why and how to install it safely.

## Portfolio examples

Start with [`examples/demo-page.html`](examples/demo-page.html) in **Nowy audyt → Kod HTML**. It describes a fictional business and deliberately contains a few findings. The supplied snapshot and reports are real outputs of the offline audit; browser-only performance measurements are unavailable in this mode.

- [PDF report](examples/demo-report.pdf) and [standalone HTML report](examples/demo-report.html)
- [Audit snapshot (JSON)](examples/demo-snapshot.json)

| | |
| --- | --- |
| ![New audit](docs/screenshots/01-new-audit.png) | ![Dashboard](docs/screenshots/03-dashboard.png) |
| ![History](docs/screenshots/04-history.png) | ![API settings with no keys](docs/screenshots/05-settings.png) |

## Known limitations

- Windows only; the interface and reports are Polish only.
- Automated accessibility and UX checks are partial and do not prove WCAG conformance.
- The application has been tested by its own automated suite and by runs on one Windows 11 machine with Python 3.12. It has no production history, no independent penetration test and no certification.
- The GitHub Actions workflow has been confirmed on three green runs (two commits); the scheduled weekly run and behaviour over time are not yet observed.
- Lighthouse and Chromium need a local installation (about 700 MiB) and a short path.
- The Chrome started by Lighthouse may contact Google services on its own (see [Data sent to external services](#data-sent-to-external-services)).
- The HTTP client ignores system proxy settings, which can block audits in some corporate networks.
- Sitemaps that contain a document-type declaration (DOCTYPE or ENTITY) are rejected as a precaution and reported in the audit.
- The log file replaces the account name and the profile, program and data directories with labels such as `%USERPROFILE%`; it still contains the addresses of audited sites, so review it before sharing.
- Python `3.12` is the only tested interpreter; `requires-python` still says `>=3.10`.
- The saved history contains content of audited websites and is not encrypted.
- The logo is an AI-generated image whose rights are not confirmed, and the example screenshots show it.
- `scripts/build_icons.py` needs Pillow 13.0.0, which has an open advisory without a fixed release (GHSA-rr9w-vmjp-9cg9, denial of service through `ImageMath` on a crafted TIFF). The script does not use `ImageMath` and opens only the project's own PNG; it is not part of the application.

## Data and edition identity

The public edition stores settings, logs and history under `%LOCALAPPDATA%\AudytowanieStronPublic`. Its credential targets are `AudytowanieStronPublic/AI/Gemini` and `AudytowanieStronPublic/AI/DeepSeek`, so it can run next to an earlier private edition without sharing any data. No API credentials, real audit history or build binaries are part of the source repository.

## Licensing

**All rights reserved.** The application's own source code, documentation and project artwork in this repository are the property of the project owner, who has chosen **not** to grant any licence: this is not open-source software. Nothing here gives permission to copy, modify, redistribute, sublicense or use the code or the logo beyond what applicable law and the GitHub Terms of Service allow for public repositories (viewing and forking within GitHub). The project owner stated on 2026-12-29 that they hold the rights to publish the code and the graphics, including the AI-generated logo, in this repository; the logo's origin stays documented in [docs/dependencies.md](docs/dependencies.md). To ask for permission, use the contact options of the repository owner's GitHub profile.

**Third-party components keep their own licences, and this reservation does not limit any right those licences give you:** the interface icons are Lucide (ISC, with MIT-licensed Feather parts; texts in `src/audyt_stron/resources/icons/`), the bundled axe-core is MPL-2.0 (files unmodified, licence texts kept next to them), and the example PDF embeds Noto fonts under the SIL Open Font License. [docs/dependencies.md](docs/dependencies.md) lists everything and separates the obligations that apply to publishing the **source code** from those that apply to distributing an **executable**. This is a technical inventory, not legal advice.
