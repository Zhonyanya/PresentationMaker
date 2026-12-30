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


def write_run_report(output, *, browser_exit, pptx_exit=None, layout_exit=None, layout_findings=()):
    artifacts = (
        "job.json", "source/website.json", "website.json", "website.pptx",
        "pptx-audit.json", "layout-audit.json",
    )
    job_file = output / "job.json"
    job = json.loads(job_file.read_text(encoding="utf-8")) if job_file.is_file() else {}
    pptx_file = output / "pptx-audit.json"
    pptx = {}
    if pptx_exit is not None and pptx_file.is_file():
        pptx = json.loads(pptx_file.read_text(encoding="utf-8"))[0]
    retained = {
        kind: {stage: len(tally[stage]) for stage in ("source", "document", "pptx")}
        for kind, tally in pptx.get("retained_source_material", {}).items()
    }
    report = {
        "job_id": job.get("job_id"),
        "job_status": job.get("last_status"),
        "passed": not (browser_exit or pptx_exit != 0 or layout_exit != 0 or layout_findings),
        "browser_exit": browser_exit,
        "pptx_exit": pptx_exit,
        "layout_exit": layout_exit,
        "layout_findings": list(layout_findings),
        "slide_count": pptx.get("actual_slides"),
        "retained_source_material": retained,
        "artifacts": [name for name in artifacts if (output / name).is_file()],
    }
    (output / "run-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return int(not report["passed"])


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

    browser_status = None
    if args.output:
        if output.exists():
            parser.error("--output must point to a new directory")
        if (
            not os.getenv("PM_BROWSER_REPORT")
            or not os.getenv("PM_BROWSER_EXPECTED_TEXT", "").strip()
        ):
            parser.error("Set PM_BROWSER_REPORT and PM_BROWSER_EXPECTED_TEXT")
        output.mkdir(parents=True, exist_ok=False)
        browser_status = subprocess.run(
            [sys.executable, str(BACKEND / "tests" / "browser_smoke.py")],
            cwd=BACKEND,
            env={**os.environ, "PM_BROWSER_ARTIFACT_DIR": str(output)},
            check=False,
        ).returncode

    required = ("website.pptx", "website.json", "cases.json")
    if not all((output / name).is_file() for name in required):
        print("Missing PPTX, document or case snapshot", file=sys.stderr)
        if output.is_dir():
            return write_run_report(output, browser_exit=browser_status)
        return 1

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
        return write_run_report(
            output, browser_exit=browser_status, pptx_exit=pptx_result,
            layout_exit=layout_result.returncode,
        )
    data = json.loads(layout_report.read_text(encoding="utf-8"))
    findings = []
    for slide in data[0]["slides"]:
        codes = {warning["code"] for warning in slide["warnings"]} & LAYOUT_FAILURES
        if codes:
            findings.append({"slide": slide["number"], "codes": sorted(codes)})
            print(f"Slide {slide['number']}: {', '.join(sorted(codes))}")
    print(f"PPTX audit: {'review required' if pptx_result else 'passed'}")
    print(f"Layout audit: {'review required' if findings else 'passed'}")
    return write_run_report(
        output, browser_exit=browser_status, pptx_exit=pptx_result,
        layout_exit=0, layout_findings=findings,
    )


if __name__ == "__main__":
    raise SystemExit(main())
