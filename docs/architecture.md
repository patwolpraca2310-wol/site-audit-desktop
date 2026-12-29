# Architecture

Audytowanie Stron 2.8.0 is a layered Windows desktop application. Python owns orchestration, rule evaluation, persistence and report construction. Qt renders the user interface. External measurement tools and API providers are accessed through separate modules, supporting clear failure states and test doubles.

```mermaid
flowchart TD
  UI[PySide6 views and controllers] --> AR[AuditRunner / core.runner]
  AR --> Input[URL / site / HTML input]
  Input --> Net[HTTP and optional browser fetching]
  Input --> Crawl[Scoped crawler / robots / sitemap]
  Net --> Engine[HTML parsing and deterministic rules]
  Crawl --> Engine
  Engine --> Lab[Optional Lighthouse / axe-core / UX / PSI]
  Lab --> Assess[Assessment / scoring / priorities]
  Assess --> Hist[(SQLite immutable snapshots)]
  Hist --> Compare[Deterministic comparison]
  Hist --> Report[Report model / HTML / Chromium PDF]
  Compare --> Report
  Hist --> AI[Optional AI interpretation]
  Compare --> AI
  AI --> Cred[Windows Credential Manager]
  AI --> API[Gemini or DeepSeek REST API]
  AI --> Hist
  Report --> UI
```

## Source layout

| Location | Responsibility |
| --- | --- |
| `src/audyt_stron/app.py`, `config.py`, `paths.py`, `logging_setup.py` | Startup, application identity, runtime resources and data paths. |
| `ui/` | Main window, navigation, themes, input/results/history/reports/settings views and background runners. |
| `core/runner.py`, `audit/`, `html/` | Request orchestration, deterministic HTML parser/rules and audit service. |
| `core/net/`, `crawl/` | HTTP fetch, URL validation, the local SOCKS5 network guard for Chromium (`guard_proxy.py`), guarded browser rendering, site scope, robots and sitemap. |
| `core/seo/`, `site/` | SEO facts, page types, similarity, link graphs, indexability and whole-site analysis. |
| `core/lab/`, `perf/`, `a11y/`, `ux/` | Lab target selection, deduplicated measurements, Lighthouse, PageSpeed, axe-core, manual and browser-derived UX evidence. |
| `core/assessment/`, `scoring.py` | Normalisation, category scoring, priorities, summaries and recommendations. |
| `core/history/`, `comparison/` | SQLite schema/migrations, serialisation and checksum verification; comparison of saved snapshots. |
| `core/ai/` | Provider registry, secret wrapper, credentials, HTTP transport, prompts, context, analysis workflow, separate AI storage. |
| `core/reporting/` | Structured report models, business framing, SVG charts, privacy filtering, standalone HTML and Chromium CDP PDF. |
| `resources/` | Application/UI icons, report styles, vendored axe-core and notices. |
| `scripts/`, `packaging/windows/` | Environment and tools, icon generation, smoke/acceptance scripts, PyInstaller and Inno Setup. |
| `tests/` | Unit, integration, edge-case, stress, security and UI coverage; synthetic fixtures and provider fakes. |

## Audit pipeline

The audit request fixes categories, scope, render mode and lab options. HTML input is parsed without a network fetch. URL mode fetches one page; site mode crawls within the selected scope and configured limits. HTTP fetching validates scheme, host, userinfo and resolved IP addresses and connects to the validated address. Chromium (rendered mode and Lighthouse) is started with the sandbox enabled and routed through an in-process SOCKS5 guard that resolves names itself, checks every address and connects to the address it checked, so DNS rebinding, redirects and sub-resources cannot reach local or private hosts. Rendered mode uses fresh browser contexts and disables downloads and service workers. See [security.md](security.md). Lab tools return explicit unavailable, failed or skipped states when services or data are missing.

The assessment combines eligible findings into deterministic scores and priorities. The snapshot captures the identified findings, coverage, methodology and scoring version. Existing algorithms and rule definitions were preserved in this edition. The application stores snapshots with a checksum; AI analysis uses separate records and therefore does not alter the original snapshot. The database schema version is 4 (version 4 adds stored problem counters used by the Dashboard; the migration is idempotent and makes a backup first). The current scoring methodology is 1.1 (as shown in the generated report). The Dashboard counts a finding as a problem when its status is error or warning.

## External interfaces

| Interface | Data and storage | Credentials |
| --- | --- | --- |
| Public web pages | HTTP(S) content and optional browser rendering; audit history is local. | None. URL userinfo is rejected. |
| Local Lighthouse / axe-core | Browser measurements and accessibility findings; local processes. | None. |
| Google PageSpeed Insights v5 | Optional URL and strategy request; lab/field results in snapshot. | Optional `AUDYT_STRON_PUBLIC_PAGESPEED_KEY`, sent in a request header. |
| Google Gemini | Sanitised, size-limited summary of the saved audit (see the README section on data sent to external services); one request per analysis. | Own key in public-edition Windows Credential Manager target. |
| DeepSeek | The same summary and the same rules as for Gemini. | Own key in public-edition Windows Credential Manager target. |
| PDF output | Local HTML → Chromium DevTools protocol, A4 PDF, scripts disabled and all network requests blocked. | None. |

## Isolation and portability

Application display name/version stay Audytowanie Stron 2.8.0. Public data identity, Windows taskbar AppUserModelID, Credential Manager targets, app-specific environment overrides, installer AppId, package distribution/CLI names and shortcut paths are distinct. No automatic import or migration from the private edition exists. Source resources resolve from the package location. Browser resources are restored under `tools/ms-playwright`; a frozen build uses `_internal/ms-playwright`. The folder can be moved and development dependencies recreated. The executable is an onedir bundle and needs its companion `_internal` directory.

Windows path length and installed browser/runtime versions can affect installation and launch. The app supports explicit user tool paths via the public-edition environment switches. Such overrides are for the user's own controlled tools; a pristine setup uses project-relative resources.
