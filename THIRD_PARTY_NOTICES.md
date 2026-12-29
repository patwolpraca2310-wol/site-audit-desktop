# Third-party notices

This file is a short pointer, not a complete notice bundle. The full technical inventory (versions, declared licences, obligations, open questions) is in [docs/dependencies.md](docs/dependencies.md). It is not legal advice.

## Third-party code contained in this repository

| Component | Location | Licence | Notes |
| --- | --- | --- | --- |
| axe-core 4.13.0 | `src/audyt_stron/resources/vendor/axe-core/` | MPL-2.0 | `axe.min.js`, the Polish locale `pl.json`, `LICENSE.txt` and `LICENSE-3RD-PARTY.txt`; all four are byte-identical (SHA-256) to the files of the npm release 4.13.0, i.e. unmodified. Source: <https://github.com/dequelabs/axe-core/tree/v4.13.0>. |
| Lucide icons (38 SVG files) | `src/audyt_stron/resources/icons/ui/`, `.../qss/` | ISC (some icons derive from Feather, MIT) | `lucide-static` 1.95.0, <https://lucide.dev>, copyright (c) 2026 Lucide Icons and Contributors; Feather copyright (c) 2013-present Cole Bemis. Full licence text: `src/audyt_stron/resources/icons/LICENSE-LUCIDE.txt`; per-file origin and the small changes made: `src/audyt_stron/resources/icons/PROVENANCE.md`. |

## Fonts embedded in the example PDF

`examples/demo-report.pdf` embeds subsets of Noto Sans, Noto Sans Mono and Noto Sans Math, copyright 2022 The Noto Project Authors, under the SIL Open Font License 1.1 (<https://openfontlicense.org>). The font files are not part of this repository; details in [docs/dependencies.md](docs/dependencies.md).

## Third-party software that is referenced, not included

Python packages (PySide6/Qt, Playwright and others) are installed from PyPI by `requirements*.txt`, Node packages (Lighthouse and others) by `npm ci` from `tools/node/package-lock.json`, and Chromium by `playwright install chromium`. None of them is copied into this repository, and each keeps its own licence. Qt is available under LGPL-3.0, GPL or a commercial licence; Chromium contains many third-party components with their own notices.

## Not included, not granted

**All rights in the application's own code, documentation and project artwork are reserved by the project owner; no licence is granted for them** (see the Licensing section of the README). This reservation does not limit any right that the licences of the third-party components above give you. The logo is an AI-generated image; the project owner stated on 2026-12-29 that they hold the rights to publish it in this repository, and its origin is documented in [docs/dependencies.md](docs/dependencies.md). The interface icons are documented in `src/audyt_stron/resources/icons/PROVENANCE.md`. No executable or installer is distributed from this repository, and the extra obligations that apply to distributing one are listed in the same document.
