# Third-party components and asset inventory

This is a technical inventory of licence metadata, obligations and open questions. It is **not legal advice** and it does not grant or assign any right. The project owner has decided to reserve all rights in the application's own source code and artwork and not to grant an open-source or any other licence (statement of 2026-12-29); this inventory records that decision and does not extend it to third-party components, which keep their own licences.

## Two separate questions

Publishing the source code and distributing a built executable create different obligations. They are kept apart here on purpose.

### 1. Publishing the source code in a repository

| Topic | Situation | Status |
| --- | --- | --- |
| Application licence | None granted: all rights reserved by the project owner (decision of 2026-12-29). Nothing in the repository permits reuse of the code beyond what law and the GitHub Terms of Service allow for public repositories. | Decided by the owner. Third-party components keep their licences; the reservation does not limit them. |
| Right to publish the code | Authorship and any employer or tool-related claims were not and cannot be verified by a technical review. | The project owner stated on 2026-12-29 that they hold the rights to publish the code. This is the owner's statement, not a technical finding; if the code was written under a contract or on behalf of an organisation, that is for the owner to have settled. |
| Python dependencies (PySide6/Qt, Playwright, pytest, Ruff, Pyrefly) | Referenced by pinned version in `requirements*.txt`; their code is **not** copied into the repository and is downloaded by the user from PyPI. | No redistribution; licence terms apply to whoever installs them. |
| Node packages (Lighthouse, axe-core and transitive packages) | Referenced by `tools/node/package-lock.json`; `node_modules` is not in the repository. | No redistribution. |
| Chromium | Downloaded by Playwright on the user's machine into `tools/ms-playwright`; not in the repository. | No redistribution. |
| axe-core copy in `src/audyt_stron/resources/vendor/axe-core/` | The only third-party code copied into the repository: axe-core 4.13.0, MPL-2.0, identical (SHA-256) to the npm release, with `LICENSE.txt` and `LICENSE-3RD-PARTY.txt` kept next to it. | Keep the licence files and headers; keep the file unmodified or publish modifications under MPL-2.0. Upstream source: [axe-core v4.13.0](https://github.com/dequelabs/axe-core/tree/v4.13.0). |
| Interface icons (38 SVG files) | Taken from Lucide, `lucide-static` 1.95.0, ISC licence (some icons derive from Feather, MIT). Origin and changes per file: `src/audyt_stron/resources/icons/PROVENANCE.md`; full licence text: `src/audyt_stron/resources/icons/LICENSE-LUCIDE.txt`. | Documented. Keep both files with the icons. |
| Logo and screenshots | Logo: AI-generated image (C2PA manifest); screenshots show the logo and the interface. | The project owner stated on 2026-12-29 that they hold the rights to publish the logo and the graphics. The origin note stays in this document. |
| Example PDF | `examples/demo-report.pdf` embeds subsets of **Noto Sans**, **Noto Sans Mono** and **Noto Sans Math** (SIL Open Font License 1.1, copyright The Noto Project Authors), which permits embedding in documents. No Microsoft font is embedded. | Documented; see "Fonts" below. |
| `tools/node/package.json` | Declares `"license": "UNLICENSED"` (an npm marker for private packages). | Consistent with the all-rights-reserved decision; no change needed. |

### 2. Distributing an executable or installer (not prepared)

No executable or installer is part of this repository and none is prepared for public distribution. Before attaching one to a release, the following must be completed (the earlier release audit found the gaps marked with *):

- **PySide6 and Qt** (LGPL-3.0-only, GPL or commercial): ship the LGPL-3.0 text and the notices of the Qt modules actually bundled*, offer the corresponding source, keep the Qt libraries replaceable (dynamic linking in the onedir layout) and state the Qt version. Qt Virtual Keyboard (GPLv3/commercial only) is removed by the build script. Alternatively obtain a commercial Qt licence.
- **Chromium and Chrome for Testing** (BSD-3-Clause plus many third-party licences): include the credits page and notices of the downloaded build*.
- **FFmpeg** inside the browser download (LGPL or GPL components depending on the build): include the licence text and a source offer*.
- **Node.js** (MIT plus bundled third-party licences) and **npm packages** (Lighthouse and transitive packages): include their notices; six packages had no licence text at the package root*.
- **Python** (PSF licence), **PyInstaller** (GPL with the bootloader exception that permits non-GPL applications) and **pyinstaller-hooks-contrib**.
- **The application's own terms**: no licence is granted (all rights reserved); distributing an executable would need the owner's own distribution terms.
- **Code signing**: the executable is unsigned and has empty company and copyright fields in its version resource*.
- The build script already collects the licence files that exist into `third-party-notices/` together with this inventory, but that collection is incomplete as listed above.

## Graphics and media

The 38 SVG interface icons are documented (Lucide, ISC) and are listed with their upstream names in `src/audyt_stron/resources/icons/PROVENANCE.md`; their hashes below are those of the files in this repository. The logo, its derived sizes and the screenshots still need the owner's confirmation.

Inspection found no licence, author name or provenance documentation next to these files, with one exception: `assets/IKONA.png` carries an embedded C2PA (Content Credentials) manifest. It states that the image was created with an AI image generator (software agent `ChatGPT`, version `gpt-image`, claim generator `OpenAI Media Service API`, digital source type `trainedAlgorithmicMedia`, timestamp 2026-09-26) and it is signed by the generator's service. That is technical evidence of how the file was made. It does not say who owns the result or under which terms it may be republished, and it is not a licence. The application icons (`app.ico`, `app_*.png`) are resized from this image by `scripts/build_icons.py` and carry no manifest of their own. Their hashes are recorded so that the owner confirms exactly these versions. Nothing here asserts that rights exist or do not exist.

| File | SHA-256 (first 16 characters) |
| --- | --- |
| **`assets/IKONA.png`** (1 file) | |
| `assets/IKONA.png` | `c64fb90d8bb09d40` |
| **Application icon sizes (`src/audyt_stron/resources/icons/`)** (9 files) | |
| `src/audyt_stron/resources/icons/app.ico` | `78ed4cdf1b7ac392` |
| `src/audyt_stron/resources/icons/app_128.png` | `cd4f1b1dcadfb882` |
| `src/audyt_stron/resources/icons/app_16.png` | `ab998d1c537d2ac4` |
| `src/audyt_stron/resources/icons/app_24.png` | `35dc09cc2b4c6474` |
| `src/audyt_stron/resources/icons/app_256.png` | `5e94416ed92e0084` |
| `src/audyt_stron/resources/icons/app_32.png` | `9be64535ef346298` |
| `src/audyt_stron/resources/icons/app_48.png` | `b69a2cab5e89409d` |
| `src/audyt_stron/resources/icons/app_512.png` | `c2badb35605dd1a4` |
| `src/audyt_stron/resources/icons/app_64.png` | `b600e5ec50050aa8` |
| **Interface icons, SVG (`resources/icons/ui/`)** (36 files) | |
| `src/audyt_stron/resources/icons/ui/alert-triangle.svg` | `b41b4a7ed5cf44cd` |
| `src/audyt_stron/resources/icons/ui/arrow-left.svg` | `4ddfa602c07d5689` |
| `src/audyt_stron/resources/icons/ui/arrow-right.svg` | `c749d6e81d0a3e6d` |
| `src/audyt_stron/resources/icons/ui/bar-chart.svg` | `b6227e8f64595b1e` |
| `src/audyt_stron/resources/icons/ui/calendar.svg` | `93ae48cb1275b224` |
| `src/audyt_stron/resources/icons/ui/check-circle.svg` | `c485b1a2f44b9ee8` |
| `src/audyt_stron/resources/icons/ui/check.svg` | `2b3e4be262d711d9` |
| `src/audyt_stron/resources/icons/ui/chevron-down.svg` | `490e2e312fc512c8` |
| `src/audyt_stron/resources/icons/ui/chevron-right.svg` | `968ca8a05dc593a4` |
| `src/audyt_stron/resources/icons/ui/clipboard.svg` | `e2efc4a5f3fa0348` |
| `src/audyt_stron/resources/icons/ui/clock.svg` | `d48a41e59b703d6a` |
| `src/audyt_stron/resources/icons/ui/code.svg` | `08fcbf20574a2d3e` |
| `src/audyt_stron/resources/icons/ui/compare.svg` | `0c32e3d47b926040` |
| `src/audyt_stron/resources/icons/ui/dashboard.svg` | `a0df784e22393c0c` |
| `src/audyt_stron/resources/icons/ui/download.svg` | `0fa532d21d2cdeba` |
| `src/audyt_stron/resources/icons/ui/folder.svg` | `43a17729b1a4b3a6` |
| `src/audyt_stron/resources/icons/ui/gauge.svg` | `df6abace7af42a9c` |
| `src/audyt_stron/resources/icons/ui/globe.svg` | `7cda5459aef128d6` |
| `src/audyt_stron/resources/icons/ui/help-circle.svg` | `f03960244430b450` |
| `src/audyt_stron/resources/icons/ui/history.svg` | `3ea290feef680b0b` |
| `src/audyt_stron/resources/icons/ui/info.svg` | `be6c1e9f9367b49c` |
| `src/audyt_stron/resources/icons/ui/keyboard.svg` | `c8fb2b61dba5660f` |
| `src/audyt_stron/resources/icons/ui/layers.svg` | `ce2afe303a160019` |
| `src/audyt_stron/resources/icons/ui/link.svg` | `d1b3aedd57ae9eca` |
| `src/audyt_stron/resources/icons/ui/list.svg` | `2145c03d15c18f87` |
| `src/audyt_stron/resources/icons/ui/new-audit.svg` | `85fa5a78cbd78cd8` |
| `src/audyt_stron/resources/icons/ui/plus.svg` | `c7e8689fcfc002a7` |
| `src/audyt_stron/resources/icons/ui/repeat.svg` | `df6556942d8c0fe3` |
| `src/audyt_stron/resources/icons/ui/reports.svg` | `f44e21230aa44df6` |
| `src/audyt_stron/resources/icons/ui/search.svg` | `2b0378c1c2f9fb37` |
| `src/audyt_stron/resources/icons/ui/settings.svg` | `ef1859050bfb87f8` |
| `src/audyt_stron/resources/icons/ui/skip.svg` | `a6e282dd0b474131` |
| `src/audyt_stron/resources/icons/ui/stop.svg` | `8fadab7848ebc673` |
| `src/audyt_stron/resources/icons/ui/upload.svg` | `9b0c5cfdec7933f5` |
| `src/audyt_stron/resources/icons/ui/x-circle.svg` | `422390a0147dd7c4` |
| `src/audyt_stron/resources/icons/ui/x.svg` | `e8a3c02bfee78591` |
| **Stylesheet icons, SVG (`resources/icons/qss/`)** (2 files) | |
| `src/audyt_stron/resources/icons/qss/chevron-down.svg` | `ed4359a02e10d3b2` |
| `src/audyt_stron/resources/icons/qss/chevron-up.svg` | `2c6b318dafc99d8e` |
| **Screenshots (`docs/screenshots/`)** (6 files) | |
| `docs/screenshots/01-new-audit.png` | `8d2785e9d2501aef` |
| `docs/screenshots/02-audit-result.png` | `bbaa383065843b5c` |
| `docs/screenshots/03-dashboard.png` | `418681f92b689f86` |
| `docs/screenshots/04-history.png` | `66d4a6cb7b87f43b` |
| `docs/screenshots/05-settings.png` | `2ab9747b87bf5baf` |
| `docs/screenshots/06-reports.png` | `bae8f2171d7310cb` |

The 03-dashboard and 05-settings screenshots were regenerated after the Dashboard counter fix and the AI data notice, from the application itself (Qt offscreen), with the fictional demo audit and an empty credential store. `examples/demo-page.html`, `examples/demo-snapshot.json` and the demo reports are synthetic and belong to the same rights decision.

## Files included in the source release

| Resource | Licence / provenance | Status |
| --- | --- | --- |
| `src/audyt_stron/resources/vendor/axe-core/axe.min.js`, `pl.json`, `VERSION` | axe-core 4.13.0, MPL-2.0 with Exhibit B in the distributed licence text. Local minified JavaScript and third-party notice match the installed npm release by SHA-256. | Preserve `LICENSE.txt`, `LICENSE-3RD-PARTY.txt` and copyright headers. Corresponding source: [axe-core v4.13.0](https://github.com/dequelabs/axe-core/tree/v4.13.0), [npm release](https://www.npmjs.com/package/axe-core/v/4.13.0). MPL-covered files remain subject to MPL; covered source and any modifications must be made available under its terms. |
| `assets/IKONA.png`, app PNGs and ICO | Original project graphic and derived icon sizes. The source image has an embedded C2PA manifest indicating AI image generation (see above); no licence or author metadata. | The project owner stated on 2026-12-29 that they hold the rights to publish the logo in this repository. That is the owner's statement; it was not verified independently, and the C2PA manifest is not a licence. Keep this provenance note. |
| SVG UI/QSS icons | Lucide `lucide-static` 1.95.0 (ISC; part of the set derives from Feather, MIT), replaced the earlier icons of unconfirmed origin on 2026-12-22. Licence text and per-file provenance next to the icons. | Documented. Keep `LICENSE-LUCIDE.txt` and `PROVENANCE.md` with the icons. |
| `resources/report/*.css` and chart generation code | Existing first-party source, no separate third-party stylesheet or chart asset metadata observed. | Covered by the owner's all-rights-reserved decision for first-party source. |
| Example HTML, JSON, HTML/PDF reports and screenshots | Synthetic local fixture audited by this edition. The example PDF was printed with Noto Sans, Noto Sans Mono and Noto Sans Math embedded (SIL OFL 1.1); see "Fonts" below. The example HTML names system fonts only and embeds none. | Application media rights follow owner confirmation. |
| Test fixtures and fakes | Synthetic inputs, local HTTP routes and lab-response fixtures; reserved example domains are used for business-demo content. | No customer history included. Some fixture literals exercise URL/credential/privacy handling and are intentionally synthetic. |

## Runtime, optional tools and build dependencies

| Component | Version | Licence / practical obligations |
| --- | --- | --- |
| Python / sqlite3 | Python 3.12.10 used for validation | PSF licence; SQLite public domain. The Python licence and bundled component notices apply when redistributing Python runtime files. |
| PySide6, PySide6 Essentials/Addons, Shiboken6 | 6.11.2 | Wheel declarations offer LGPL-3.0-only or GPL variants; Qt also offers commercial licensing. Check the actual shipped Qt modules, provide appropriate notices and corresponding source/access, preserve ability to replace LGPL libraries and comply with the applicable LGPL terms if distributing the binary. [Qt for Python licensing](https://doc.qt.io/qtforpython-6/), [module notices](https://doc.qt.io/qtforpython-6/licenses.html), [Qt PDF licensing](https://doc.qt.io/qt-6/qtpdf-licensing.html). |
| Playwright Python | 1.63.0 | Apache-2.0; preserve applicable licence and notice files. [Upstream](https://github.com/microsoft/playwright-python). |
| Chromium / Chrome for Testing, Chromium Headless Shell, FFmpeg and supporting browser helpers | Browser revisions installed by Playwright 1.63.0 | Multiple third-party licences. Browser binary distribution requires the corresponding upstream notices and careful review of the bundled browser, FFmpeg and helper binaries. [Chromium source and licence](https://chromium.googlesource.com/chromium/src/+/main/LICENSE), [Playwright](https://github.com/microsoft/playwright). |
| Node.js | System Node 22.19+ or Playwright's bundled Node | MIT plus third-party licences, included Node notices when distributing. [Node.js licence](https://github.com/nodejs/node/blob/main/LICENSE). |
| Lighthouse | 13.5.0 | Apache-2.0. Preserve licence, notices and licences for transitive packages when bundling. [Upstream](https://github.com/GoogleChrome/lighthouse). |
| axe-core | 4.13.0 | MPL-2.0 (see source resource above). |
| PyInstaller | 6.22.3 | GPL exception permits bundled software under its own licence subject to dependency licences. [PyInstaller licence](https://pyinstaller.org/en/stable/license.html). |
| Inno Setup | 6 (optional compiler) | Review the upstream licence for the compiler/version in use before distributing installer binaries. Compiler is not bundled in source. [Inno Setup](https://jrsoftware.org/isinfo.php). |
| API integrations | Gemini, DeepSeek, Google PageSpeed Insights v5 | Access governed by provider terms and user accounts. No SDK, key or paid account is included. |

## Python environment inventory

The following inventory records the package metadata observed in a clean environment created from `requirements-dev.txt` and `requirements-build.txt`. Pillow appears in the table only because the maintainer's environment had it installed; it is **not** in any requirements file of this repository. It is optional and used solely by `scripts/build_icons.py` to regenerate the application icons. Its current release 13.0.0 carries advisory GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940, moderate, denial of service in `ImageMath` on a crafted TIFF) for which no fixed version existed on 2026-12-22. The script does not use `ImageMath` and opens only the project's own PNG; the safe procedure (separate temporary environment, `pip-audit` first) is in the header of the script. The vulnerability is documented here, not hidden by excluding the package from scans. The application's own package is not assigned a licence.

| Package | Version | Licence metadata |
| --- | --- | --- |
| altgraph | 0.17.5 | MIT |
| colorama | 0.4.6 | BSD License |
| greenlet | 3.5.6 | MIT AND PSF-2.0 |
| iniconfig | 2.3.1 | MIT |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pefile | 2024.8.26 | MIT |
| pillow | 13.0.0 | MIT-CMU |
| pip | 26.3.1 | MIT |
| playwright | 1.63.0 | Apache-2.0 |
| pluggy | 1.7.0 | MIT |
| pyee | 13.0.1 | MIT |
| Pygments | 2.21.0 | BSD-2-Clause |
| pyinstaller | 6.22.3 | GPLv2-or-later with a special exception which allows to use PyInstaller to build and distribute non-free programs (including commercial ones) |
| pyinstaller-hooks-contrib | 2026.11 | Apache Software License / GNU General Public License v2 (GPLv2) |
| pyrefly | 1.3.1 | MIT License |
| PySide6 | 6.11.2 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| PySide6_Addons | 6.11.2 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| PySide6_Essentials | 6.11.2 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| pytest | 9.1.1 | MIT |
| pywin32-ctypes | 0.2.3 | BSD-3-Clause |
| ruff | 0.16.9 | MIT |
| setuptools | 84.2.1 | MIT |
| shiboken6 | 6.11.2 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| typing_extensions | 4.16.0 | PSF-2.0 |

## Node.js lockfile inventory

114 resolved npm entries. Registry URLs resolve to `registry.npmjs.org`. The license values are read from the lockfile. Local installs restore package licence files where the publisher includes them. At inspection, 108 of 114 npm packages declared a licence and carried a root-level notice or licence file; six others declare licence metadata but require obtaining the corresponding text or identifying nested notices before public binary redistribution.

| Package path (relative to `tools/node`) | Version | Declared licence |
| --- | --- | --- |
| `node_modules/@formatjs/ecma402-abstract` | 2.3.6 | MIT |
| `node_modules/@formatjs/fast-memoize` | 2.2.7 | MIT |
| `node_modules/@formatjs/icu-messageformat-parser` | 2.11.4 | MIT |
| `node_modules/@formatjs/icu-skeleton-parser` | 1.8.16 | MIT |
| `node_modules/@formatjs/intl-localematcher` | 0.6.2 | MIT |
| `node_modules/@opentelemetry/api` | 1.9.1 | Apache-2.0 |
| `node_modules/@opentelemetry/api-logs` | 0.220.0 | Apache-2.0 |
| `node_modules/@opentelemetry/core` | 2.11.0 | Apache-2.0 |
| `node_modules/@opentelemetry/instrumentation` | 0.220.0 | Apache-2.0 |
| `node_modules/@opentelemetry/resources` | 2.11.0 | Apache-2.0 |
| `node_modules/@opentelemetry/sdk-trace` | 2.11.0 | Apache-2.0 |
| `node_modules/@opentelemetry/sdk-trace-base` | 2.11.0 | Apache-2.0 |
| `node_modules/@opentelemetry/semantic-conventions` | 1.43.0 | Apache-2.0 |
| `node_modules/@paulirish/trace_engine` | 0.0.65 | BSD-3-Clause |
| `node_modules/@puppeteer/browsers` | 3.3.0 | Apache-2.0 |
| `node_modules/@puppeteer/browsers/node_modules/ansi-regex` | 6.6.0 | MIT |
| `node_modules/@puppeteer/browsers/node_modules/ansi-styles` | 6.2.3 | MIT |
| `node_modules/@puppeteer/browsers/node_modules/cliui` | 9.0.1 | ISC |
| `node_modules/@puppeteer/browsers/node_modules/cliui/node_modules/string-width` | 7.2.0 | MIT |
| `node_modules/@puppeteer/browsers/node_modules/emoji-regex` | 10.6.0 | MIT |
| `node_modules/@puppeteer/browsers/node_modules/string-width` | 8.3.0 | MIT |
| `node_modules/@puppeteer/browsers/node_modules/strip-ansi` | 7.2.0 | MIT |
| `node_modules/@puppeteer/browsers/node_modules/wrap-ansi` | 9.0.2 | MIT |
| `node_modules/@puppeteer/browsers/node_modules/wrap-ansi/node_modules/string-width` | 7.2.0 | MIT |
| `node_modules/@puppeteer/browsers/node_modules/yargs` | 18.2.1 | MIT |
| `node_modules/@puppeteer/browsers/node_modules/yargs-parser` | 22.0.1 | ISC |
| `node_modules/@sentry/conventions` | 0.16.0 | MIT |
| `node_modules/@sentry/core` | 10.75.3 | MIT |
| `node_modules/@sentry/node` | 10.75.3 | MIT |
| `node_modules/@sentry/node-core` | 10.75.3 | MIT |
| `node_modules/@sentry/opentelemetry` | 10.75.3 | MIT |
| `node_modules/@sentry/server-utils` | 10.75.3 | MIT |
| `node_modules/@types/node` | 26.6.3 | MIT |
| `node_modules/ajv` | 8.20.0 | MIT |
| `node_modules/ajv-formats` | 3.0.1 | MIT |
| `node_modules/ansi-colors` | 4.1.3 | MIT |
| `node_modules/ansi-regex` | 5.0.1 | MIT |
| `node_modules/ansi-styles` | 4.3.0 | MIT |
| `node_modules/atomically` | 2.1.1 | MIT |
| `node_modules/axe-core` | 4.13.0 | MPL-2.0 |
| `node_modules/chrome-launcher` | 1.2.1 | Apache-2.0 |
| `node_modules/chromium-bidi` | 157.0.8090-0 | Apache-2.0 |
| `node_modules/cjs-module-lexer` | 2.2.1 | MIT |
| `node_modules/cliui` | 8.0.1 | ISC |
| `node_modules/color-convert` | 2.0.1 | MIT |
| `node_modules/color-name` | 1.1.4 | MIT |
| `node_modules/configstore` | 7.1.0 | BSD-2-Clause |
| `node_modules/csp_evaluator` | 1.1.8 | Apache-2.0 |
| `node_modules/debug` | 4.4.3 | MIT |
| `node_modules/decimal.js` | 10.6.0 | MIT |
| `node_modules/define-lazy-prop` | 2.0.0 | MIT |
| `node_modules/devtools-protocol` | 0.0.1687809 | BSD-3-Clause |
| `node_modules/dot-prop` | 9.0.0 | MIT |
| `node_modules/emoji-regex` | 8.0.0 | MIT |
| `node_modules/enquirer` | 2.4.1 | MIT |
| `node_modules/es-module-lexer` | 3.0.2 | MIT |
| `node_modules/escalade` | 3.2.0 | MIT |
| `node_modules/escape-string-regexp` | 4.0.0 | MIT |
| `node_modules/fast-deep-equal` | 3.1.3 | MIT |
| `node_modules/fast-uri` | 3.1.9 | BSD-3-Clause |
| `node_modules/get-caller-file` | 2.0.5 | ISC |
| `node_modules/get-east-asian-width` | 1.7.0 | MIT |
| `node_modules/graceful-fs` | 4.2.11 | ISC |
| `node_modules/http-link-header` | 1.1.4 | MIT |
| `node_modules/image-ssim` | 0.2.0 | MIT |
| `node_modules/import-in-the-middle` | 3.5.1 | Apache-2.0 |
| `node_modules/intl-messageformat` | 10.7.18 | BSD-3-Clause |
| `node_modules/is-docker` | 2.2.1 | MIT |
| `node_modules/is-fullwidth-code-point` | 3.0.0 | MIT |
| `node_modules/is-wsl` | 2.2.0 | MIT |
| `node_modules/jpeg-js` | 0.4.4 | BSD-3-Clause |
| `node_modules/js-library-detector` | 6.7.0 | MIT |
| `node_modules/json-schema-traverse` | 1.0.0 | MIT |
| `node_modules/legacy-javascript` | 0.0.1 | Apache-2.0 |
| `node_modules/lighthouse` | 13.5.0 | Apache-2.0 |
| `node_modules/lighthouse-logger` | 2.0.2 | Apache-2.0 |
| `node_modules/lighthouse-stack-packs` | 1.12.3 | Apache-2.0 |
| `node_modules/lodash-es` | 4.18.1 | MIT |
| `node_modules/lookup-closest-locale` | 6.2.0 | MIT |
| `node_modules/marky` | 1.3.0 | Apache-2.0 |
| `node_modules/mitt` | 3.0.1 | MIT |
| `node_modules/modern-tar` | 0.8.7 | MIT |
| `node_modules/module-details-from-path` | 1.0.4 | MIT |
| `node_modules/ms` | 2.1.3 | MIT |
| `node_modules/open` | 8.4.2 | MIT |
| `node_modules/puppeteer-core` | 25.19.0 | Apache-2.0 |
| `node_modules/puppeteer-core/node_modules/devtools-protocol` | 0.0.1724436 | BSD-3-Clause |
| `node_modules/puppeteer-core/node_modules/ws` | 8.23.4 | MIT |
| `node_modules/require-directory` | 2.1.1 | MIT |
| `node_modules/require-from-string` | 2.0.2 | MIT |
| `node_modules/require-in-the-middle` | 8.0.1 | MIT |
| `node_modules/robots-parser` | 3.0.1 | MIT |
| `node_modules/speedline-core` | 1.4.3 | MIT |
| `node_modules/string-width` | 4.2.3 | MIT |
| `node_modules/strip-ansi` | 6.0.1 | MIT |
| `node_modules/stubborn-fs` | 2.0.0 | MIT |
| `node_modules/stubborn-utils` | 1.0.2 | MIT |
| `node_modules/third-party-web` | 0.30.0 | MIT |
| `node_modules/tldts-core` | 7.4.16 | MIT |
| `node_modules/tldts-icann` | 7.4.16 | MIT |
| `node_modules/tslib` | 2.8.1 | 0BSD |
| `node_modules/type-fest` | 4.41.0 | (MIT OR CC0-1.0) |
| `node_modules/typed-query-selector` | 2.12.3 | MIT |
| `node_modules/undici-types` | 8.9.0 | MIT |
| `node_modules/web-features` | 3.40.0 | Apache-2.0 |
| `node_modules/webdriver-bidi-protocol` | 1.0.2 | Apache-2.0 |
| `node_modules/when-exit` | 2.1.5 | MIT |
| `node_modules/wrap-ansi` | 7.0.0 | MIT |
| `node_modules/ws` | 7.5.16 | MIT |
| `node_modules/xdg-basedir` | 5.1.0 | MIT |
| `node_modules/y18n` | 5.0.8 | ISC |
| `node_modules/yargs` | 17.7.3 | MIT |
| `node_modules/yargs-parser` | 21.1.1 | ISC |
| `node_modules/zod` | 4.6.7 | MIT |

## Fonts

- **Example PDF.** `examples/demo-report.pdf` embeds subsets of Noto Sans (regular, medium, semibold, bold), Noto Sans Mono and Noto Sans Math. They are distributed under the SIL Open Font License 1.1 (copyright 2022 The Noto Project Authors; sources <https://github.com/notofonts/latin-greek-cyrillic> for Sans and Mono, <https://github.com/notofonts/math> for Math), which allows embedding in documents. Noto Sans Math supplies the arrow and comparison symbols that Noto Sans lacks. The font files themselves are **not** in this repository. They were taken from the npm packages `@expo-google-fonts/noto-sans` 0.4.2, `noto-sans-mono` 0.4.2 and `noto-sans-math` 0.4.2.
- **How the PDF was made.** The report HTML is produced by the application unchanged. For this example only, the printing step was given the Noto fonts as `data:` URIs (the application blocks every network address while printing, including `data:` fonts, so this needed a local variant of the print call that blocks only network schemes). The application itself still prints with the fonts installed on the machine (Segoe UI on Windows), exactly as before; a PDF you export yourself therefore embeds those system fonts, and their embedding terms are the user's concern.
- **Application interface.** The interface uses fonts installed on the computer; no font file is shipped with the application.
