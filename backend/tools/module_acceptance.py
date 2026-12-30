"""Trace table observations through the v4 request without sending documents to a model."""

import argparse
import hashlib
import json
from collections import Counter
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdf

from app.presentations.pdf_blocks import read_pdf_import
from app.presentations.source_blocks import SourceDocument, TableBlock
from tools.embedded_holdout import page_pdf
from tools.input_audit import audit_source, boundary_case, capture, synthetic_source


def _matches_source(source, table, fact, cells, col):
    if "header_path" not in fact:
        return (fact.get("source_row") == list(cells)
                and fact.get("source_header") == list(table.rows[0]))
    path = fact["header_path"]
    expected = [c if i in (1, col) else None for i, c in enumerate(cells, 1)]
    if (not path or fact.get("source_row") != expected or path[-1]["column"] != col
            or fact.get("source_header") != list(table.rows[path[0]["row"] - 1])):
        return False
    for cell in path:
        if table.rows[cell["row"] - 1][cell["column"] - 1] != cell["text"]:
            return False
    proof = fact["support"]
    block = next(b for b in source.blocks if b.id == proof["block_id"])
    text = (block.rows[proof["row"] - 1][proof["column"] - 1]
            if block.kind == "table" else block.text)
    return (block.page == proof["page"] == table.page and 0 <= proof["start"] < proof["stop"]
            and proof["stop"] <= len(text) and text[proof["start"]:proof["stop"]] == proof["quote"])


def trace(source, table, probes):
    """Probes use one-based addresses, exact OCR spelling and optional semantic qualifiers."""
    payload, (planned, graph, selected) = capture(source)
    anchors = [a for a in payload["source_anchors"]
               if a["source"].get("block_id") == table.id
               and a["source"].get("page") == table.page]
    checks = []
    for row, col, label, value, qualifiers in probes:
        cells = table.rows[row-1] if 1 <= row <= len(table.rows) else ()
        valid = bool(1 <= col <= len(cells) and cells[0] == label and cells[col-1] == value)
        line = "\t".join(c or "" for c in cells)
        address = dict(block_id=table.id, page=table.page, row=row, column=col)

        def matches(edge, row=row, col=col, cells=cells, qualifiers=qualifiers):
            fields = dict(edge.qualifiers)
            return (edge.page == table.page and fields.get("table") == table.id
                    and fields.get("row") == str(row) and edge.table_column == col
                    and edge.table_row == cells and qualifiers.items() <= fields.items())

        facts = [fact for fact in payload.get("source_facts", [])
                 if address.items() <= fact["source"].items()
                 and _matches_source(source, table, fact, cells, col)
                 and qualifiers.items() <= fact["qualifiers"].items()]
        checks.append(dict(
            row=row, column=col, imported=valid,
            text=valid and any(s == line or s == f"row {row}: {line}"
                               for s in payload["text"].splitlines()),
            anchor=valid and any(" ".join(line.split()) in a["excerpt"] for a in anchors),
            graph=valid and any(matches(e) for e in graph.edges),
            selected=valid and any(matches(item.edge) for item in selected),
            fact=valid and len(facts) == 1,
        ))
    columns = sum(len(h["columns"]) for h in payload.get("table_headers", [])
                  if h["block_id"] == table.id)
    addresses = [[f["source"]["row"], f["source"]["column"]]
                 for f in payload.get("source_facts", [])
                 if f["source"]["block_id"] == table.id and "column" in f["source"]]
    return dict(preserved=table in planned.blocks, comparable=table.comparable, columns=columns,
                fact_cells=addresses,
                edges=len(graph.edges), selected=len(selected),
                facts=len(payload.get("source_facts", [])), checks=checks)


def control(count):
    table = TableBlock("control", (
        ("Показатель", "2024 г., млн руб.", "в % к 2023 г."),
        ("Отгрузка", "132", "116,6"), ("Продажи", "238", "115,9"),
    ), count+1)
    blocks = synthetic_source(count).blocks if count else ()
    source = SourceDocument((*blocks, table))
    return trace(source, table, [
        (r, 3, name, value, dict(period="2024 г. к 2023 г.", unit="%", value=value))
        for r, (name, _, value) in enumerate(table.rows[1:], 2)
    ])


def document(stream):
    source, missing = read_pdf_import(stream)
    coverage = []
    result = audit_source(source, coverage)
    pages = {b.page for b in source.blocks if b.page is not None}
    visible = {c.page for c in coverage if c.status in ("full", "partial", "anchor_only")}
    return dict(result, pages=len(pages), flagged=len(missing),
                tables=sum(b.kind == "table" for b in source.blocks),
                coverage=dict(Counter(c.status for c in coverage)),
                absent_pages=sorted(pages-visible),
                last=dict(Counter(c.status for c in coverage if c.page == max(pages, default=0))))


def trial(folder):
    specs = json.loads(Path(__file__).with_name("embedded_holdout.json").read_bytes())
    inputs = []
    for prefix in ("razv", "stat", "2010.11929"):
        name, = [f for f in specs if f.startswith(prefix)]
        path = folder / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != specs[name]["sha256"]:
            raise ValueError(f"Different PDF: {name}")
        inputs.append(path)
    result = {}
    with pdf.PdfDocument(inputs[1]) as doc:
        for mode, shift in (("scan", 0), ("native", 1)):
            source, missing = read_pdf_import(page_pdf(doc, 2, mode))
            tables = [b for b in source.blocks if b.kind == "table"]
            result[mode] = {"tables": len(tables), "flagged": len(missing)}
            if len(tables) == 1:
                result[mode].update(trace(source, tables[0], [
                    (4 + shift, 2, "Прирост, м/м", "15,9%", dict(
                        basis="м/м", period="за декабрь 2024 г.", delta="15,9",
                        unit="%", direction="increase")),
                    (5 + shift, 3, "Прирост, г/г", "16,6%", dict(
                        basis="г/г", period="на 01.01.2025", delta="16,6",
                        unit="%", direction="increase")),
                ]))
    for path in inputs[:2]:
        with path.open("rb") as stream:
            result[path.name] = document(stream)
    packet = BytesIO()
    with pdf.PdfDocument.new() as out:
        for path in inputs:
            with pdf.PdfDocument(path) as doc:
                out.import_pages(doc)
        out.save(packet)
    packet.seek(0)
    result["collection"] = document(packet)
    result["controls"] = {n: control(n) for n in (0, 200)}
    result["boundaries"] = [boundary_case(n, full=True) for n in (119, 120, 200)]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(trial(parser.parse_args().folder), indent=2))
