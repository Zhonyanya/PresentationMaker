"""Run browser generation and audit the exact saved document and downloaded PPTX."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from tools import pptx_acceptance

BACKEND = Path(__file__).resolve().parents[1]
FRONTEND = BACKEND.parent / "frontend"
LAYOUT_FAILURES = {
    "empty-content", "estimated-text-clipping", "outside-slide",
    "outside-content-band", "overlapping-content",
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="New directory for a browser run")
    mode.add_argument(
        "--saved", type=Path, help="Audit existing snapshots without generating again"
    )
    args = parser.parse_args(argv)
    output = (args.output or args.saved).resolve()
    vite_node = FRONTEND / "node_modules" / "vite-node" / "vite-node.mjs"
    if not vite_node.is_file():
        parser.error("Install frontend dependencies before running the layout audit")

    browser_status = 0
    if args.output:
        if output.exists():
            parser.error("--output must point to a new directory")
        if (
            not os.getenv("PM_BROWSER_REPORT")
            or not os.getenv("PM_BROWSER_EXPECTED_TEXT", "").strip()
        ):
            parser.error("Set PM_BROWSER_REPORT and PM_BROWSER_EXPECTED_TEXT")
        browser_status = subprocess.run(
            [sys.executable, str(BACKEND / "tests" / "browser_smoke.py")],
            cwd=BACKEND,
            env={**os.environ, "PM_BROWSER_ARTIFACT_DIR": str(output)},
            check=False,
        ).returncode

    required = ("website.pptx", "website.json", "cases.json")
    if not all((output / name).is_file() for name in required):
        print("Missing PPTX, document or case snapshot", file=sys.stderr)
        return browser_status or 1

    pptx_result = pptx_acceptance.main([
        "--cases", str(output / "cases.json"),
        "--pptx-dir", str(output),
        "--document-dir", str(output),
        "--source-dir", str(output / "source"),
        "--output", str(output / "pptx-audit.json"),
    ])
    layout_report = output / "layout-audit.json"
    layout_result = subprocess.run(
        ["node", str(vite_node), "scripts/audit-layout.ts",
         "--output", str(layout_report), str(output / "website.json")],
        cwd=FRONTEND,
        check=False,
    )
    if layout_result.returncode:
        return layout_result.returncode
    data = json.loads(layout_report.read_text(encoding="utf-8"))
    layout_failed = False
    for slide in data[0]["slides"]:
        codes = {warning["code"] for warning in slide["warnings"]} & LAYOUT_FAILURES
        if codes:
            layout_failed = True
            print(f"Slide {slide['number']}: {', '.join(sorted(codes))}")
    print(f"PPTX audit: {'review required' if pptx_result else 'passed'}")
    print(f"Layout audit: {'review required' if layout_failed else 'passed'}")
    return int(bool(browser_status or pptx_result or layout_failed))


if __name__ == "__main__":
    raise SystemExit(main())
