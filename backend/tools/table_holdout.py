"""Offline evaluation of frozen table rules on unseen public PDF pages."""

import argparse
import hashlib
import json
import subprocess
import unicodedata
from collections import Counter
from pathlib import Path

import pypdfium2 as pdf

from app.presentations.pdf_blocks import read_pdf_import
from tools.embedded_holdout import page_pdf
from tools.input_audit import capture

GOLD = Path(__file__).with_suffix(".json")
PROTOCOL = "bfbd571519f700173014fbe15ec8e1eef98dbfc0"


def norm(value):
    clean = unicodedata.normalize("NFC", value or "").casefold()
    clean = clean.replace("−", "-").replace("≥", ">=").replace("≤", "<=")
    return "".join(clean.split())


def locate(table, probe):
    if probe["locator"]:
        column, label = probe["locator"]
        matches = [
            i
            for i, row in enumerate(table.rows, 1)
            if norm(row[column - 1]).startswith(norm(label))
        ]
    else:
        _, column, label = probe["path"][0]
        matches = [
            i + probe["row"] - 1
            for i, row in enumerate(table.rows, 1)
            if norm(row[column - 1]) == norm(label)
        ]
    if len(matches) == 1 and matches[0] <= len(table.rows):
        return matches[0]
    return None


def path_key(path):
    return [(h["row"], h["column"], norm(h["text"])) for h in path]


def valid_proof(doc, table, fact):
    proof = fact.get("support", {})
    block = next((b for b in doc.blocks if b.id == proof.get("block_id")), None)
    if not block or block.page != table.page or table.page != proof.get("page"):
        return False
    if block.kind == "table":
        r, c = proof.get("row", 0), proof.get("column", 0)
        if block.id != table.id or not 1 <= r <= len(block.rows):
            return False
        if not 1 <= c <= len(block.rows[r - 1]):
            return False
        text = block.rows[r - 1][c - 1] or ""
    elif block.kind == "text":
        text = block.text
    else:
        return False
    start, stop = proof.get("start", -1), proof.get("stop", -1)
    return 0 <= start < stop <= len(text) and text[start:stop] == proof.get("quote")


def valid_change(doc, table, row, probe, path, fact):
    metric, period, basis = probe["change"]
    value = norm(probe["value"])
    expected = dict(
        period=period,
        basis=basis,
        unit="%",
        delta=value.strip("+-").rstrip("%"),
        direction="decrease" if value.startswith("-") else "increase",
    )
    col = probe["col"]
    masked = [v if i in (1, col) else None for i, v in enumerate(table.rows[row - 1], 1)]
    return (
        fact.get("relation") == "metric_change"
        and fact.get("status") == "reported"
        and norm(fact.get("subject")) == norm(fact.get("target")) == norm(metric)
        and all(norm(fact.get("qualifiers", {}).get(k)) == norm(v) for k, v in expected.items())
        and fact.get("source_row") == masked
        and path_key(fact.get("header_path", [])) == path
        and valid_proof(doc, table, fact)
    )


def score(case, doc, payload):
    tables = [b for b in doc.blocks if b.kind == "table"]
    grids = [t for t in tables if t.rows and all(len(r) == case["cols"] for r in t.rows)]
    table = grids[0] if len(grids) == 1 else None
    headers = [h for h in payload.get("table_headers", []) if table and h["block_id"] == table.id]
    facts = [f for f in payload.get("source_facts", []) if "column" in f["source"]]
    cells = []
    for p in case["probes"]:
        col = p["col"]
        row = locate(table, p) if table else None
        check = {"target": "change" in p, "row": row}
        cells.append(check)
        paths = [path_key(c["path"]) for h in headers for c in h["columns"] if c["column"] == col]
        check["emitted"] = bool(paths)
        roles = {tuple(norm(h[2]) for h in q["path"]) for q in case["probes"] if q["col"] != col}
        check["swapped"] = any(tuple(v for _, _, v in path) in roles for path in paths)
        if not row:
            continue
        data = table.rows[row - 1]
        check["value"] = norm(data[col - 1]) == norm(p["value"])
        line = "\t".join(v or "" for v in data)
        check["text"] = f"\n{line}\n" in "\n" + payload["text"] + "\n" or (
            f"\nrow {row}: {line}\n" in "\n" + payload["text"] + "\n"
        )
        expected = [(r + row - p["row"], c, norm(v)) for r, c, v in p["path"]]
        check["header"] = all(
            1 <= r < row and norm(table.rows[r - 1][c - 1]) == v for r, c, v in expected
        )
        check["path"] = check["header"] and paths == [expected]
        check["linked"] = check["value"] and check["text"] and check["path"]
        if "change" in p:
            addr = dict(block_id=table.id, page=table.page, row=row, column=col)
            found = [f for f in facts if addr.items() <= f["source"].items()]
            check["fact"] = (
                check["value"]
                and check["header"]
                and len(found) == 1
                and valid_change(doc, table, row, p, expected, found[0])
            )
    return dict(tables=len(tables), grids=len(grids), facts=len(facts), checks=cells)


def summary(results):
    checks = [c for result in results.values() for c in result["checks"]]
    counts = Counter(k for c in checks for k, v in c.items() if v is True)
    facts = sum(result["facts"] for result in results.values())
    incorrect = sum(c["emitted"] and c.get("path") is False for c in checks)
    unlocated = sum(c["emitted"] and c["row"] is None for c in checks)
    return dict(
        cells=len(checks),
        values=counts["value"],
        headers=counts["header"],
        emitted=counts["emitted"],
        paths=counts["path"],
        linked=counts["linked"],
        wrong_paths=incorrect,
        unlocated_paths=unlocated,
        swapped=counts["swapped"],
        targets=counts["target"],
        confirmed=counts["fact"],
        addressed=facts,
        unreviewed=facts - counts["fact"],
        passed=(
            counts["linked"] >= 15
            and counts["fact"] == counts["target"] == 4
            and not incorrect
            and not counts["swapped"]
            and facts == counts["fact"]
        ),
    )


def freeze_check():
    root = GOLD.parents[1]
    revision = json.loads(GOLD.read_bytes())["revision"]
    for ref, files in (
        (
            revision,
            [
                "app",
                "presentation_ml",
                "tools/input_audit.py",
                "tools/embedded_holdout.py",
                "uv.lock",
            ],
        ),
        (PROTOCOL, ["tools/table_holdout.json", "../docs/TABLE_HOLDOUT_PROTOCOL.md"]),
    ):
        subprocess.run(["git", "diff", "--quiet", ref, "--", *files], cwd=root, check=True)


def trial(folder):
    freeze_check()
    spec = json.loads(GOLD.read_bytes())
    report = {"revision": spec["revision"], "protocol": PROTOCOL}
    return _measure(folder, spec, report)


def regression(folder):
    """Re-use the labelled pages for development, never as independent acceptance."""
    root = GOLD.parents[1]
    subprocess.run(
        ["git", "diff", "--quiet", PROTOCOL, "--", "tools/table_holdout.json",
         "../docs/TABLE_HOLDOUT_PROTOCOL.md"], cwd=root, check=True,
    )
    spec = json.loads(GOLD.read_bytes())
    report = {"mode": "regression", "baseline": spec["revision"], "protocol": PROTOCOL}
    return _measure(folder, spec, report)


def _measure(folder, spec, report):
    for mode in ("native", "scan"):
        results = {}
        for key, case in spec["cases"].items():
            file = folder / (key + ".pdf")
            if hashlib.sha256(file.read_bytes()).hexdigest() != case["sha256"]:
                raise ValueError(f"Different PDF: {key}")
            with pdf.PdfDocument(file) as pdf_doc:
                doc, missing = read_pdf_import(page_pdf(pdf_doc, case["page"] - 1, mode))
            payload, (planned, _, _) = capture(doc)
            results[key] = dict(score(case, planned, payload), flagged=len(missing))
        report[mode] = dict(results=results, summary=summary(results))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--regression", action="store_true", help=regression.__doc__)
    args = parser.parse_args()
    run = regression if args.regression else trial
    print(json.dumps(run(args.folder), indent=2))
