# Icon provenance

## Application icon (`app*.png`, `app.ico`)

Derived from `assets/IKONA.png`, an image generated with an AI model (ChatGPT, image model `gpt-image`, 2026-09-26). The PNG carries an embedded C2PA manifest that records this. The derived files are scaled copies made by `scripts/build_icons.py`. This is a statement of origin, not a confirmation of rights; see `docs/dependencies.md`.

## Interface icons (`ui/*.svg`, `qss/*.svg`)

All 38 SVG files are taken from **Lucide** (<https://lucide.dev>), package `lucide-static` **version 1.95.0** (npm registry integrity `sha512-V6qNSrEYPU6ANk/NTuSy1WLvlpJ9SJr5Bm4G1SniJpW4IgGmb3V8EzyIwbgOe7ROBgizwpSIArF/RVx2OmVetw==`, source repository <https://github.com/lucide-icons/lucide>). They replaced an earlier set whose origin could not be confirmed.

- **Licence:** ISC, copyright (c) 2026 Lucide Icons and Contributors. The upstream licence file also states that some Lucide icons derive from the Feather project and are under the MIT licence, copyright (c) 2013-present Cole Bemis. The complete upstream text is in [LICENSE-LUCIDE.txt](LICENSE-LUCIDE.txt) (byte-identical to the `LICENSE` file of the package, SHA-256 `b495047bd93a9b06913511076f504daba17d5bbeb3e0650f3bb53a4220329c57`) and must be kept with the icons.
- **Changes made to the files:** removed the `class`, `width` and `height` attributes and the line breaks, set `stroke-width` to 1.75 (the width the interface used before; upstream uses 2), added a comment naming the source icon. The icon geometry is unchanged. The comment sits before the `<svg>` tag in `ui/*.svg` and inside the `<svg>` element in `qss/*.svg` (with a comment in front, the style-sheet icons made the interface repaint measurably slower in one of the project's responsiveness tests). Two deliberate exceptions: `qss/chevron-*.svg` have a fixed stroke colour `#A3AAC0` and stroke width 2.25, because Qt style sheets cannot recolour an image; `ui/stop.svg` has an enlarged `viewBox` (`-3 -3 30 30`) and stroke width 2.2, which draws the same square smaller, as in the previous interface.
- **Colour:** `ui/*.svg` use `currentColor`, which the application replaces at draw time (`ui/icons.py`).

| File | Lucide icon | SHA-256 of the upstream file (first 12 characters) |
| --- | --- | --- |
| `ui/alert-triangle.svg` | `triangle-alert` | `bded78eeaf82` |
| `ui/arrow-left.svg` | `arrow-left` | `16cf756c1840` |
| `ui/arrow-right.svg` | `arrow-right` | `6a2342d18918` |
| `ui/bar-chart.svg` | `chart-no-axes-column` | `1b7eae8df114` |
| `ui/calendar.svg` | `calendar` | `817798687d89` |
| `ui/check.svg` | `check` | `4a329f55bf8c` |
| `ui/check-circle.svg` | `circle-check` | `736b8f4f1da0` |
| `ui/chevron-down.svg` | `chevron-down` | `e5c28ca1566f` |
| `ui/chevron-right.svg` | `chevron-right` | `7055ce72e512` |
| `ui/clipboard.svg` | `clipboard` | `68f9d398b5ff` |
| `ui/clock.svg` | `clock` | `2c56de61865c` |
| `ui/code.svg` | `code` | `b2b814365e92` |
| `ui/compare.svg` | `arrow-right-left` | `ef099391ddef` |
| `ui/dashboard.svg` | `layout-dashboard` | `5cdec23393cf` |
| `ui/download.svg` | `download` | `4a228e4c711c` |
| `ui/folder.svg` | `folder` | `8d2df6645dff` |
| `ui/gauge.svg` | `gauge` | `48d363c758dc` |
| `ui/globe.svg` | `globe` | `29981d01059f` |
| `ui/help-circle.svg` | `circle-help` | `dc7206573d17` |
| `ui/history.svg` | `history` | `02c74f9c7de7` |
| `ui/info.svg` | `info` | `dc23485714aa` |
| `ui/keyboard.svg` | `keyboard` | `f02de8831ad0` |
| `ui/layers.svg` | `layers` | `95d36635ee12` |
| `ui/link.svg` | `link` | `8a4a52114a91` |
| `ui/list.svg` | `list` | `5f8ba20f5bc7` |
| `ui/new-audit.svg` | `zoom-in` | `db3b3d3b355f` |
| `ui/plus.svg` | `plus` | `118fc39f793d` |
| `ui/repeat.svg` | `refresh-cw` | `27358da8a5f4` |
| `ui/reports.svg` | `file-text` | `d6b89b7febbf` |
| `ui/search.svg` | `search` | `72aba8d4a1f6` |
| `ui/settings.svg` | `settings` | `d9df70885469` |
| `ui/skip.svg` | `ban` | `6163e5066bea` |
| `ui/stop.svg` | `square` | `40cc9ed8163b` |
| `ui/upload.svg` | `upload` | `9730ba841ee8` |
| `ui/x-circle.svg` | `circle-x` | `2ae508f6dc8c` |
| `ui/x.svg` | `x` | `92e2f35a430f` |
| `qss/chevron-down.svg` | `chevron-down` | `e5c28ca1566f` |
| `qss/chevron-up.svg` | `chevron-up` | `daf24dd58e0a` |

The interface icons are therefore **not** covered by any licence the owner may later choose for the application's own code; they stay under the licences above.
