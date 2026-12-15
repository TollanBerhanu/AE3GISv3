"""Build a dataset from a recording: ``python -m services.datasets.worker --spec spec.json``.

Runs as a child process of the backend (``services.datasets.build``), so a
build never blocks the app's event loop and cancelling it kills it outright.
It imports only the pure ``domain.datasets`` package, NFStream and pyarrow.

1. **Flows**: NFStream over each capture point's pcap (bidirectional flows
   with its statistical features), plus AE3GIS columns (capture point, the
   node at each end, times since the recording started) and, when labeling
   is on, each flow's label from the recording's ledger and the recipe's rules.
2. **Features**: one pass over every packet feeds the window and count
   feature sets; each packet carries the label of the flow it belongs to.
3. **Package**: CSV and/or Parquet tables, ``labels.json``, ``manifest.json``
   and a ``README.md`` data dictionary, into the spec's output directory.

Progress goes to stdout as JSON lines (``{"k": "stage"|"progress"|"warn"|
"done"|"error", …}``); anything else a library prints there is ignored by
the reader. The outcome is ``result.json``.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import traceback
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from domain.datasets.addressing import AddressBook
from domain.datasets.features import (
    ColumnDoc,
    CountFeatures,
    FeatureSet,
    FlowLabels,
    LabelColumns,
    WindowFeatures,
    flow_key,
    label_counts,
)
from domain.datasets.flowcols import flow_columns
from domain.datasets.labels import FlowView, Labeler, rules_from, specs_from_blocks
from domain.datasets.ledger import fold
from domain.datasets.manifest import manifest, readme
from domain.datasets.packets import read_pcap

PROGRESS_EVERY_PACKETS = 50_000


def emit(kind: str, **fields: Any) -> None:
    sys.stdout.write(json.dumps({"k": kind, **fields}) + "\n")
    sys.stdout.flush()


# ── tables ──────────────────────────────────────────────────────────────


def _cast(value: Any, typ: str) -> Any:
    if value is None or value == "":
        return None
    try:
        if typ == "int":
            return int(value)
        if typ == "float":
            return float(value)
    except (TypeError, ValueError):
        return None
    if isinstance(value, list | tuple | dict):
        return json.dumps(value)
    return str(value)


class Table:
    """Rows of one output table, written as CSV and/or Parquet."""

    def __init__(self, name: str, columns: list[ColumnDoc], description: str) -> None:
        self.name = name
        self.columns = columns
        self.description = description
        self.rows: list[dict[str, Any]] = []

    def add(self, row: dict[str, Any]) -> None:
        self.rows.append(row)

    def _typed(self) -> Iterator[dict[str, Any]]:
        for row in self.rows:
            yield {c.name: _cast(row.get(c.name), c.type) for c in self.columns}

    def write(self, out: Path, formats: list[str]) -> list[dict[str, Any]]:
        files = []
        names = [c.name for c in self.columns]
        if "csv" in formats:
            path = out / f"{self.name}.csv"
            with path.open("w", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=names)
                writer.writeheader()
                for row in self._typed():
                    writer.writerow(row)
            files.append(
                {"name": path.name, "rows": len(self.rows), "description": self.description}
            )
        if "parquet" in formats:
            import pyarrow as pa
            import pyarrow.parquet as pq

            types = {"int": pa.int64(), "float": pa.float64(), "str": pa.string()}
            schema = pa.schema([(c.name, types.get(c.type, pa.string())) for c in self.columns])
            table = pa.Table.from_pylist(list(self._typed()), schema=schema)
            path = out / f"{self.name}.parquet"
            pq.write_table(table, path, compression="zstd")
            files.append(
                {
                    "name": path.name,
                    "rows": len(self.rows),
                    "description": self.description + " (Parquet)",
                }
            )
        return files


# ── the build ───────────────────────────────────────────────────────────


def _flows(
    spec: dict[str, Any], labeler: Labeler | None, book: AddressBook
) -> tuple[Table | None, dict[str, FlowLabels], list[str]]:
    from nfstream import NFStreamer

    opts = spec["outputs"]["flow_options"]
    t0 = spec["t0"]
    table: Table | None = None
    by_point: dict[str, FlowLabels] = {}
    warnings: list[str] = []
    caps = spec["captures"]
    for i, cap in enumerate(caps):
        emit("stage", stage="flows", point=cap["id"], i=i + 1, n=len(caps))
        labels = by_point.setdefault(cap["id"], FlowLabels())
        streamer = NFStreamer(
            source=str(Path(spec["recording_dir"]) / cap["file"]),
            statistical_analysis=bool(opts["statistical"]),
            splt_analysis=int(opts["splt"]),
            idle_timeout=int(opts["idle_timeout_s"]),
            active_timeout=int(opts["active_timeout_s"]),
            n_meters=int(spec.get("meters") or 1),
        )
        count = 0
        for flow in streamer:
            names = list(flow.keys())
            if table is None:
                table = Table(
                    "flows",
                    flow_columns(names, labeled=labeler is not None),
                    "Bidirectional flows (NFStream), one per capture point that saw them",
                )
            row = dict(zip(names, flow.values(), strict=True))
            first = row["bidirectional_first_seen_ms"] / 1000.0
            last = row["bidirectional_last_seen_ms"] / 1000.0
            src, dst = book.node_of(row["src_ip"]), book.node_of(row["dst_ip"])
            row.update(
                capture_point=cap["id"],
                src_node=src or "",
                dst_node=dst or "",
                src_name=book.name_of(src),
                dst_name=book.name_of(dst),
                t_start_s=round(first - t0, 6),
                t_end_s=round(last - t0, 6),
            )
            label = None
            if labeler is not None:
                res = labeler.label(
                    FlowView(
                        row["src_ip"],
                        row["dst_ip"],
                        int(row["src_port"] or 0),
                        int(row["dst_port"] or 0),
                        int(row["protocol"]),
                        first,
                        last,
                    )
                )
                label = res.label
                row.update(
                    label=res.label,
                    label_tier=res.tier,
                    label_blocks=";".join(res.blocks),
                    label_rule=res.rule or "",
                    labels_matched=";".join(res.matched),
                )
            labels.add(
                flow_key(
                    int(row["protocol"]),
                    row["src_ip"],
                    int(row["src_port"] or 0),
                    row["dst_ip"],
                    int(row["dst_port"] or 0),
                ),
                first,
                last,
                label or "",
            )
            table.add(row)
            count += 1
        if count == 0:
            warnings.append(f"No IP flows at {cap['id']}")
    return table, by_point, warnings


def _features(
    spec: dict[str, Any],
    sets: list[FeatureSet],
    flow_labels: dict[str, FlowLabels],
    labeled: bool,
) -> int:
    caps = spec["captures"]
    seen = 0
    for i, cap in enumerate(caps):
        emit("stage", stage="features", point=cap["id"], i=i + 1, n=len(caps))
        labels = flow_labels.get(cap["id"])
        for h in read_pcap(Path(spec["recording_dir"]) / cap["file"]):
            lab: str | None = None
            if labeled and labels is not None and h.ip:
                lab = labels.lookup(flow_key(h.proto, h.src, h.sport, h.dst, h.dport), h.ts)
                lab = lab or None  # the default label
            for fs in sets:
                fs.consume(cap["id"], h, lab if h.ip else None)
            seen += 1
            if seen % PROGRESS_EVERY_PACKETS == 0:
                emit("progress", stage="features", packets=seen)
    return seen


def build(spec: dict[str, Any]) -> dict[str, Any]:
    started = time.time()
    out = Path(spec["out_dir"])
    out.mkdir(parents=True, exist_ok=True)
    recipe = spec["recipe"]
    outputs = spec["outputs"]
    labeling = spec["labeling"]
    labeled = bool(labeling.get("enabled"))
    order = list(labeling.get("labels") or [])
    default = str(labeling.get("default_label") or "unlabeled")
    book = AddressBook(spec["addresses"])
    events = [
        json.loads(line)
        for line in (Path(spec["recording_dir"]) / "ledger.ndjson").read_text().splitlines()
        if line.strip()
    ]
    ledger = fold(events, ended_at=spec["t_end"])
    labeler = None
    if labeled:
        labeler = Labeler(
            specs=specs_from_blocks(recipe["blocks"], order),
            ledger=ledger,
            book=book,
            rules=rules_from(labeling.get("rules") or [], order),
            default_label=default,
            guard_pre_s=float(labeling.get("guard_pre_s", 0.5)),
            guard_post_s=float(labeling.get("guard_post_s", 2.0)),
        )
    warnings: list[str] = []
    files: list[dict[str, Any]] = []
    tables_doc: dict[str, list[ColumnDoc]] = {}
    counts: dict[str, dict[str, int]] = {}
    tiers: dict[str, int] = {}

    # Flows also label packets, so they run whenever labels or flows are wanted.
    flow_table, flow_labels = None, {}
    if outputs["flows"] or (labeled and (outputs["windows"] or outputs["counts"])):
        flow_table, flow_labels, w = _flows(spec, labeler, book)
        warnings += w
    if outputs["flows"] and flow_table is not None:
        files += flow_table.write(out, outputs["formats"])
        tables_doc["flows"] = flow_table.columns
        if labeled:
            counts["flows"] = label_counts((r["label"] for r in flow_table.rows), order, default)
            tiers = dict(Counter(r["label_tier"] for r in flow_table.rows))

    sets: list[FeatureSet] = []
    columns = LabelColumns(order, default) if labeled else None
    t0, t_end, w = spec["t0"], spec["t_end"], float(outputs["window_s"])
    if outputs["windows"]:
        sets.append(WindowFeatures(t0, w, t_end=t_end, labels=columns))
    if outputs["counts"]:
        sets.append(CountFeatures(t0, w, book, t_end=t_end, labels=columns))
    packets = _features(spec, sets, flow_labels, labeled) if sets else 0
    descriptions = {
        "windows": f"Window features: per capture point and {w:g} s window",
        "counts": f"Count features: per capture point, {w:g} s window and node",
    }
    for fs in sets:
        table = Table(fs.name, fs.columns(), descriptions[fs.name])
        for row in fs.rows():
            table.add(row)
        files += table.write(out, outputs["formats"])
        tables_doc[fs.name] = table.columns
        if labeled:
            counts[fs.name] = label_counts((r["label"] for r in table.rows), order, default)

    if labeled:
        (out / "labels.json").write_text(
            json.dumps({"labels": [*order, default], "counts": counts, "tiers": tiers}, indent=2)
        )
        files.append(
            {
                "name": "labels.json",
                "rows": None,
                "description": "The labels (priority order), rows per label and table, how flows were labelled",
            }
        )
    caveats = list(spec.get("caveats") or [])
    if len(spec["captures"]) > 1:
        caveats.append(
            "A flow that crosses several capture points appears once per point "
            "(see capture_point); deduplicate before training on all of them."
        )
    if book.conflicts:
        caveats.append(
            "Addresses claimed by several nodes map to none: " + ", ".join(sorted(book.conflicts))
        )
    m = manifest(
        recipe={**recipe, "labeling": labeling, "outputs": outputs},
        recording=spec["recording"],
        build={
            **spec["build"],
            "labeled": labeled,
            "packets": packets,
            "seconds": round(time.time() - started, 2),
        },
        topology=spec["topology"],
        files=files,
        counts=counts,
        versions=spec.get("versions") or {},
        caveats=caveats + warnings,
    )
    (out / "manifest.json").write_text(json.dumps(m, indent=2, default=str))
    ext = "csv" if "csv" in outputs["formats"] else "parquet"
    doc_tables = {f"{name}.{ext}": cols for name, cols in tables_doc.items()}
    (out / "README.md").write_text(readme(m, doc_tables))
    files = [
        {
            "name": "README.md",
            "rows": None,
            "description": "What this dataset is: files, timeline, labels and every column",
        },
        {"name": "manifest.json", "rows": None, "description": "How it was made, machine-readable"},
        *files,
    ]
    result = {
        "labeled": labeled,
        "files": files,
        "counts": counts,
        "labels": [*order, default] if labeled else [],
        "tiers": tiers,
        "rows": {f["name"].rsplit(".", 1)[0]: f["rows"] for f in files if f["rows"] is not None},
        "packets": packets,
        "warnings": warnings,
        "seconds": round(time.time() - started, 2),
    }
    (out / "result.json").write_text(json.dumps(result, indent=2))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--spec", required=True)
    args = parser.parse_args(argv)
    try:
        spec = json.loads(Path(args.spec).read_text())
        build(spec)
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        emit("error", message=f"{type(exc).__name__}: {exc}")
        return 1
    emit("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
