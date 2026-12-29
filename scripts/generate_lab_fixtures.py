"""Generuje pliki testowe Etapów 8–9 z prawdziwych przebiegów Lighthouse i axe-core.

Uruchamia lokalną witrynę testową (``tests/lab_site.py``) z celowymi problemami, mierzy stronę
``/wolna`` lokalnym Lighthouse (Mobile i Desktop) i analizuje ``/dostepnosc`` przez axe-core,
a potem zapisuje PRZYCIĘTE raporty w ``tests/fixtures/lab`` (bez zrzutów ekranu i danych
niepotrzebnych aplikacji). Dzięki temu testy parsera nie wymagają Node.js ani Chromium.

Użycie (po aktualizacji Lighthouse lub axe-core):
    .venv\\Scripts\\python scripts\\generate_lab_fixtures.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
os.environ["AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK"] = "1"

from tests.lab_site import routes  # noqa: E402
from tests.web import LocalSite  # noqa: E402

from audyt_stron.core.a11y.axe import execute_axe  # noqa: E402
from audyt_stron.core.net.browser_fetcher import BrowserFetcher  # noqa: E402
from audyt_stron.core.net.models import FetchOptions  # noqa: E402
from audyt_stron.core.net.security import NetworkPolicy  # noqa: E402
from audyt_stron.core.perf.lighthouse import LighthouseRunner  # noqa: E402
from audyt_stron.core.perf.models import FormFactor  # noqa: E402
from audyt_stron.core.perf.tools import LighthouseTools  # noqa: E402

TARGET = ROOT / "tests" / "fixtures" / "lab"
KEEP_TOP = (
    "lighthouseVersion",
    "requestedUrl",
    "mainDocumentUrl",
    "finalDisplayedUrl",
    "finalUrl",
    "fetchTime",
    "gatherMode",
    "runWarnings",
    "userAgent",
    "entities",
)
KEEP_SETTINGS = ("formFactor", "screenEmulation", "throttling", "throttlingMethod", "locale")
HIDDEN_AUDITS = (
    "network-requests",
    "resource-summary",
    "layout-shifts",
    "server-response-time",
    "diagnostics",
    "interactive",
)


def trim_report(report: dict[str, Any], base: str) -> dict[str, Any]:
    performance = report["categories"]["performance"]
    audit_ids = {ref["id"] for ref in performance["auditRefs"]} | set(HIDDEN_AUDITS)
    audit_ids -= {"screenshot-thumbnails", "final-screenshot", "script-treemap-data"}
    trimmed: dict[str, Any] = {key: report[key] for key in KEEP_TOP if key in report}
    trimmed["configSettings"] = {
        key: report["configSettings"][key]
        for key in KEEP_SETTINGS
        if key in report["configSettings"]
    }
    trimmed["categories"] = {
        "performance": {key: performance[key] for key in ("id", "title", "score", "auditRefs")}
    }
    trimmed["audits"] = {
        audit_id: report["audits"][audit_id]
        for audit_id in sorted(audit_ids)
        if audit_id in report["audits"]
    }
    text = json.dumps(trimmed, ensure_ascii=False)
    return json.loads(text.replace(base, "https://sklep.example"))


def main() -> int:
    tools = LighthouseTools.detect()
    if not tools.available:
        print(tools.description)
        return 1
    TARGET.mkdir(parents=True, exist_ok=True)
    with LocalSite({}, keep_alive=True) as site:
        third_party = site.base.replace("127.0.0.1", "localhost")
        site.routes.update(routes(third_party))
        base = site.base
        with (
            tempfile.TemporaryDirectory() as raw_dir,
            LighthouseRunner(tools, report_dir=Path(raw_dir)) as runner,
        ):
            for mode in FormFactor:
                run = runner.run(site.url("/wolna"), mode)
                print(mode.label, run.score, run.error or "ok")
                raw = json.loads(
                    (Path(raw_dir) / f"lighthouse-{mode.value}.json").read_text("utf-8")
                )
                trimmed = trim_report(raw, base)
                trimmed = json.loads(
                    json.dumps(trimmed, ensure_ascii=False).replace(
                        third_party, "https://cdn.widget.example"
                    )
                )
                (TARGET / f"lighthouse_{mode.value}.json").write_text(
                    json.dumps(trimmed, ensure_ascii=False, indent=1), encoding="utf-8"
                )
        fetcher = BrowserFetcher(FetchOptions(policy=NetworkPolicy.from_environment()))
        captured: dict[str, Any] = {}
        with fetcher.session() as session:
            session.render(
                site.url("/dostepnosc"),
                hook=lambda page, url, cancel: captured.update(execute_axe(page, url, cancel)),
            )
        text = json.dumps(captured, ensure_ascii=False, indent=1).replace(
            base, "https://sklep.example"
        )
        (TARGET / "axe_dostepnosc.json").write_text(text, encoding="utf-8")
        print("axe-core:", len(captured.get("violations", [])), "naruszonych reguł")
    return 0


if __name__ == "__main__":
    sys.exit(main())
