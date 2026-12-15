"""Build a dataset from a recording: ``python -m services.datasets.worker --spec spec.json``.

Runs as a child process of the backend (``services.datasets.build``), at a
low CPU priority, so a build never blocks the app's event loop and cancelling
it kills it outright. It imports only the pure ``domain.datasets`` package,
NFStream and pyarrow (and runs ``tshark`` for display filters).

The work is split into units, one per capture point of each group, run by a
pool of ``workers`` processes. A unit reads its point's pcap chunks in order,
a batch at a time (consecutive chunks up to ``batch_bytes``, joined), so its
memory holds one batch's flows and the windows still open, whatever the
recording's length:

1. **Display filter** (if the group has one): ``tshark`` keeps the batch's
   matching packets.
2. **Flows**: NFStream over the batch (bidirectional flows with its
   statistical features), plus AE3GIS columns (capture point, the node at each
   end, times since the recording started) and, when labeling is on, each
   flow's label from the recording's ledger and the recipe's rules. Flows are
   cut where batches meet, as NFStream's active timeout cuts long ones.
3. **Features**: one pass over the batch's packets feeds the window and count
   feature sets; each packet carries the label of the flow it belongs to.
   Windows that ended before the batch's last packet are written and forgotten.

Each unit writes its rows to part files as it goes; the group's parts are then
joined into ``groups/<group>/{flows,windows,counts}.{csv,parquet}``. Last come
``labels.json``, ``manifest.json`` and a ``README.md`` data dictionary.

Progress goes to stdout as JSON lines (``{"k": "stage"|"progress"|"warn"|
"done"|"error", …}``); anything else a library prints there is ignored by
the reader. The outcome is ``result.json``.
"""

from __future__ import annotations

import argparse
import csv
import json
import multiprocessing
import os
import shutil
import subprocess
import sys
import time
import traceback
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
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

PROGRESS_EVERY_PACKETS = 200_000
BATCH_BYTES = 512 * 1024 * 1024
ROWS_PER_GROUP = 20_000  # Parquet row group, and rows buffered before one is written
PCAP_HEADER = 24
PARTS = ".parts"
TMP = ".tmp"
TABLES = ("flows", "windows", "counts")


def emit(kind: str, **fields: Any) -> None:
    sys.stdout.write(json.dumps({"k": kind, **fields}) + "\n")
    sys.stdout.flush()


# ── writing tables ──────────────────────────────────────────────────────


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


def _schema(columns: list[ColumnDoc]) -> Any:
    import pyarrow as pa

    types = {"int": pa.int64(), "float": pa.float64(), "str": pa.string()}
    return pa.schema([(c.name, types.get(c.type, pa.string())) for c in columns])


class PartWriter:
    """Rows of one table, written as they come (CSV and/or Parquet row
    groups): ``<base>.csv`` / ``<base>.parquet``."""

    def __init__(self, base: Path, columns: list[ColumnDoc], formats: list[str]) -> None:
        self.base = base
        self.columns = columns
        self.rows = 0
        self._buf: list[dict[str, Any]] = []
        self._csv_fh = None
        self._csv = None
        self._pq = None
        self._parquet = "parquet" in formats
        if "csv" in formats:
            self._csv_fh = Path(f"{base}.csv").open("w", newline="")  # noqa: SIM115
            self._csv = csv.DictWriter(self._csv_fh, fieldnames=[c.name for c in columns])
            self._csv.writeheader()

    def add(self, row: dict[str, Any]) -> None:
        typed = {c.name: _cast(row.get(c.name), c.type) for c in self.columns}
        self.rows += 1
        if self._csv is not None:
            self._csv.writerow(typed)
        if self._parquet:
            self._buf.append(typed)
            if len(self._buf) >= ROWS_PER_GROUP:
                self._flush()

    def _flush(self) -> None:
        if not self._buf:
            return
        import pyarrow as pa
        import pyarrow.parquet as pq

        schema = _schema(self.columns)
        if self._pq is None:
            self._pq = pq.ParquetWriter(f"{self.base}.parquet", schema, compression="zstd")
        self._pq.write_table(pa.Table.from_pylist(self._buf, schema=schema))
        self._buf = []

    def close(self) -> None:
        if self._parquet:
            self._flush()
            if self._pq is not None:
                self._pq.close()
        if self._csv_fh is not None:
            self._csv_fh.close()


def merge(parts: list[Path], dst: Path, columns: list[ColumnDoc], formats: list[str]) -> None:
    """Join units' part files (``<part>.csv``/``.parquet``) into ``dst.csv`` /
    ``dst.parquet``, streaming (one row group at a time)."""
    if "csv" in formats:
        with Path(f"{dst}.csv").open("w", newline="") as out:
            csv.writer(out).writerow([c.name for c in columns])
            for part in parts:
                path = Path(f"{part}.csv")
                if not path.is_file():
                    continue
                with path.open(newline="") as src:
                    src.readline()  # its header
                    shutil.copyfileobj(src, out, 1 << 20)
    if "parquet" in formats:
        import pyarrow as pa
        import pyarrow.parquet as pq

        schema = _schema(columns)
        with pq.ParquetWriter(f"{dst}.parquet", schema, compression="zstd") as writer:
            wrote = False
            for part in parts:
                path = Path(f"{part}.parquet")
                if not path.is_file():
                    continue
                pf = pq.ParquetFile(path)
                for i in range(pf.num_row_groups):
                    writer.write_table(pf.read_row_group(i).cast(schema))
                    wrote = True
            if not wrote:
                writer.write_table(pa.Table.from_pylist([], schema=schema))


# ── reading chunks ──────────────────────────────────────────────────────


def batches(chunks: list[Path], max_bytes: int) -> Iterator[list[Path]]:
    """Consecutive non-empty chunks, up to ``max_bytes`` a batch (a bigger
    chunk alone)."""
    batch: list[Path] = []
    size = 0
    for c in chunks:
        try:
            n = c.stat().st_size
        except OSError:
            continue
        if n <= PCAP_HEADER:
            continue
        if batch and size + n > max_bytes:
            yield batch
            batch, size = [], 0
        batch.append(c)
        size += n
    if batch:
        yield batch


def join(batch: list[Path], dst: Path) -> Path:
    """One pcap of a batch's chunks (their headers are the same tcpdump's):
    the chunk itself when there is one."""
    if len(batch) == 1:
        return batch[0]
    with dst.open("wb") as out:
        for i, c in enumerate(batch):
            with c.open("rb") as src:
                if i:
                    src.seek(PCAP_HEADER)
                shutil.copyfileobj(src, out, 1 << 20)
    return dst


def display_filter(src: Path, flt: str, dst: Path) -> Path:
    """The packets of ``src`` a Wireshark display filter keeps."""
    tshark = shutil.which("tshark")
    if tshark is None:
        raise RuntimeError("tshark is not installed here, so display filters cannot be applied")
    proc = subprocess.run(
        [tshark, "-n", "-r", str(src), "-Y", flt, "-F", "pcap", "-w", str(dst)],
        capture_output=True,
        text=True,
        timeout=None,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError(f"tshark: {err[-1] if err else f'exit {proc.returncode}'}")
    return dst


# ── a unit: one capture point ───────────────────────────────────────────

_CONTEXT: dict[str, Any] = {}


def _context(spec: dict[str, Any]) -> dict[str, Any]:
    """What every unit of a build shares (built once per process)."""
    key = spec["out_dir"]
    if _CONTEXT.get("key") == key:
        return _CONTEXT
    labeling = spec["labeling"]
    labeled = bool(labeling.get("enabled"))
    order = list(labeling.get("labels") or [])
    default = str(labeling.get("default_label") or "unlabeled")
    book = AddressBook(spec["addresses"])
    labeler = None
    if labeled:
        with (Path(spec["recording_dir"]) / "ledger.ndjson").open() as fh:
            events = [json.loads(line) for line in fh if line.strip()]
        labeler = Labeler(
            specs=specs_from_blocks(spec["recipe"]["blocks"], order),
            ledger=fold(events, ended_at=spec["t_end"]),
            book=book,
            rules=rules_from(labeling.get("rules") or [], order),
            default_label=default,
            guard_pre_s=float(labeling.get("guard_pre_s", 0.5)),
            guard_post_s=float(labeling.get("guard_post_s", 2.0)),
        )
    _CONTEXT.clear()
    _CONTEXT.update(
        key=key,
        labeled=labeled,
        order=order,
        default=default,
        book=book,
        labeler=labeler,
        columns=LabelColumns(order, default) if labeled else None,
    )
    return _CONTEXT


def _flow_rows(
    path: Path, spec: dict[str, Any], ctx: dict[str, Any], point: str, labels: FlowLabels
) -> Iterator[tuple[list[str], dict[str, Any]]]:
    from nfstream import NFStreamer

    opts = spec["outputs"]["flow_options"]
    t0 = spec["t0"]
    book: AddressBook = ctx["book"]
    labeler: Labeler | None = ctx["labeler"]
    streamer = NFStreamer(
        source=str(path),
        statistical_analysis=bool(opts["statistical"]),
        splt_analysis=int(opts["splt"]),
        idle_timeout=int(opts["idle_timeout_s"]),
        active_timeout=int(opts["active_timeout_s"]),
        n_meters=int(spec.get("meters") or 1),
    )
    for flow in streamer:
        names = list(flow.keys())
        row = dict(zip(names, flow.values(), strict=True))
        first = row["bidirectional_first_seen_ms"] / 1000.0
        last = row["bidirectional_last_seen_ms"] / 1000.0
        src, dst = book.node_of(row["src_ip"]), book.node_of(row["dst_ip"])
        row.update(
            capture_point=point,
            src_node=src or "",
            dst_node=dst or "",
            src_name=book.name_of(src),
            dst_name=book.name_of(dst),
            t_start_s=round(first - t0, 6),
            t_end_s=round(last - t0, 6),
        )
        label = ""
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
            label,
        )
        yield names, row


def run_unit(spec: dict[str, Any], gi: int, pi: int) -> dict[str, Any]:
    """Build one capture point of one group into part files."""
    ctx = _context(spec)
    g = spec["groups"][gi]
    p = g["points"][pi]
    point = str(p["name"])
    out = Path(spec["out_dir"])
    parts = out / PARTS / g["folder"]
    tmp = out / TMP
    parts.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    outputs = spec["outputs"]
    formats = outputs["formats"]
    labeled = ctx["labeled"]
    base = parts / f"{pi:05d}"
    t0, t_end, w = spec["t0"], spec["t_end"], float(outputs["window_s"])
    idle = float(outputs["flow_options"].get("idle_timeout_s") or 120)
    sets: list[FeatureSet] = []
    if outputs["windows"]:
        sets.append(WindowFeatures(t0, w, t_end=t_end, labels=ctx["columns"], idle_s=idle))
    if outputs["counts"]:
        sets.append(CountFeatures(t0, w, ctx["book"], t_end=t_end, labels=ctx["columns"]))
    writers: dict[str, PartWriter] = {
        fs.name: PartWriter(Path(f"{base}.{fs.name}"), fs.columns(), formats) for fs in sets
    }
    columns: dict[str, list[ColumnDoc]] = {fs.name: fs.columns() for fs in sets}
    counts: dict[str, Counter] = {name: Counter() for name in TABLES}
    tiers: Counter = Counter()
    want_flows = bool(outputs["flows"])
    flow_pass = want_flows or (labeled and bool(sets))
    flow_writer: PartWriter | None = None
    packets = 0
    flows = 0
    rec_dir = Path(spec["recording_dir"])
    chunks = [rec_dir / c for c in p.get("chunks") or []]

    def write(name: str, row: dict[str, Any]) -> None:
        writers[name].add(row)
        if labeled:
            counts[name][row["label"]] += 1

    for bi, batch in enumerate(batches(chunks, int(spec.get("batch_bytes") or BATCH_BYTES))):
        made: list[Path] = []
        src = join(batch, tmp / f"{gi}-{pi}-{bi}.pcap")
        if src not in batch:
            made.append(src)
        if g.get("display_filter"):
            src = display_filter(src, g["display_filter"], tmp / f"{gi}-{pi}-{bi}-f.pcap")
            made.append(src)
        flow_labels = FlowLabels()
        if flow_pass and src.stat().st_size > PCAP_HEADER:
            for names, row in _flow_rows(src, spec, ctx, point, flow_labels):
                flows += 1
                if not want_flows:
                    continue
                if flow_writer is None:
                    columns["flows"] = flow_columns(names, labeled=labeled)
                    flow_writer = PartWriter(Path(f"{base}.flows"), columns["flows"], formats)
                flow_writer.add(row)
                if labeled:
                    counts["flows"][row["label"]] += 1
                    tiers[row["label_tier"]] += 1
        last_ts = None
        for h in read_pcap(src):
            lab: str | None = None
            if labeled and h.ip:
                key = flow_key(h.proto, h.src, h.sport, h.dst, h.dport)
                lab = flow_labels.lookup(key, h.ts) or None  # None: the default label
            for fs in sets:
                fs.consume(point, h, lab if h.ip else None)
            last_ts = h.ts
            packets += 1
            if packets % PROGRESS_EVERY_PACKETS == 0:
                emit("progress", stage="features", point=f"{g['name']}: {point}", packets=packets)
        if last_ts is not None:
            for fs in sets:
                for row in fs.flush(fs.index(last_ts)):
                    write(fs.name, row)
        for f in made:
            f.unlink(missing_ok=True)
    for fs in sets:
        for row in fs.flush(None):
            write(fs.name, row)
    for wr in writers.values():
        wr.close()
    if flow_writer is not None:
        flow_writer.close()
    rows = {name: wr.rows for name, wr in writers.items()}
    if want_flows:
        rows["flows"] = flow_writer.rows if flow_writer is not None else 0
    warnings = []
    if flow_pass and flows == 0:
        warnings.append(f"No IP flows at {g['name']}: {point}")
    return {
        "group": gi,
        "point": pi,
        "base": str(base),
        "rows": rows,
        "columns": {k: [asdict(c) for c in v] for k, v in columns.items()},
        "counts": {k: dict(v) for k, v in counts.items() if v},
        "tiers": dict(tiers),
        "packets": packets,
        "warnings": warnings,
    }


# ── the build ───────────────────────────────────────────────────────────

DESCRIPTIONS = {
    "flows": "Bidirectional flows (NFStream), one per capture point that saw them",
    "windows": "Window features: per capture point and {w:g} s window",
    "counts": "Count features: per capture point, {w:g} s window and node",
}


def _units(spec: dict[str, Any]) -> list[dict[str, Any]]:
    units = [(gi, pi) for gi, g in enumerate(spec["groups"]) for pi in range(len(g["points"]))]
    n = len(units)
    emit("stage", stage="build", point="", i=0, n=n)
    workers = max(1, min(int(spec.get("workers") or 1), n or 1))
    results: list[dict[str, Any]] = []

    def done(r: dict[str, Any], k: int) -> None:
        results.append(r)
        g = spec["groups"][r["group"]]
        name = g["points"][r["point"]]["name"]
        emit("stage", stage="build", point=f"{g['name']}: {name}", i=k, n=n)

    if workers == 1:
        for k, (gi, pi) in enumerate(units, start=1):
            done(run_unit(spec, gi, pi), k)
    else:
        # Spawned, not forked: NFStream and pyarrow start threads of their own.
        mp = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=workers, mp_context=mp) as pool:
            futures = [pool.submit(run_unit, spec, gi, pi) for gi, pi in units]
            for k, f in enumerate(as_completed(futures), start=1):
                done(f.result(), k)
    return sorted(results, key=lambda r: (r["group"], r["point"]))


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
    formats = outputs["formats"]
    w = float(outputs["window_s"])
    results = _units(spec)

    emit("stage", stage="package", point="", i=0, n=len(spec["groups"]))
    files: list[dict[str, Any]] = []
    tables_doc: dict[str, list[ColumnDoc]] = {}
    totals: dict[str, Counter] = {name: Counter() for name in TABLES}
    tiers: Counter = Counter()
    group_out = []
    warnings: list[str] = []
    packets = 0
    wanted = [t for t in TABLES if outputs[t]]
    for gi, g in enumerate(spec["groups"]):
        mine = [r for r in results if r["group"] == gi]
        gdir = out / "groups" / g["folder"]
        gdir.mkdir(parents=True, exist_ok=True)
        g_counts: dict[str, dict[str, int]] = {}
        g_tiers: Counter = Counter()
        g_rows: dict[str, int] = {}
        for r in mine:
            packets += r["packets"]
            warnings += r["warnings"]
            g_tiers.update(r["tiers"])
        for table in wanted:
            cols_raw = next((r["columns"][table] for r in mine if table in r["columns"]), None)
            if cols_raw is None:  # no flow anywhere in the group: nothing to describe
                continue
            cols = [ColumnDoc(**c) for c in cols_raw]
            tables_doc.setdefault(table, cols)
            parts = [Path(f"{r['base']}.{table}") for r in mine if r["rows"].get(table)]
            merge(parts, gdir / table, cols, formats)
            n = sum(r["rows"].get(table, 0) for r in mine)
            g_rows[table] = n
            desc = DESCRIPTIONS[table].format(w=w) + f" ({g['name']})"
            for fmt in formats:
                files.append(
                    {
                        "name": f"groups/{g['folder']}/{table}.{fmt}",
                        "group": g["id"],
                        "rows": n,
                        "description": desc + (" (Parquet)" if fmt == "parquet" else ""),
                    }
                )
            if labeled:
                c: Counter = Counter()
                for r in mine:
                    c.update(r["counts"].get(table) or {})
                totals[table].update(c)
                g_counts[table] = label_counts(c, order, default)
        tiers.update(g_tiers)
        group_out.append(
            {
                "id": g["id"],
                "name": g["name"],
                "folder": g["folder"],
                "points": len(g["points"]),
                "packets": sum(r["packets"] for r in mine),
                "rows": g_rows,
                "counts": g_counts,
                "tiers": dict(g_tiers),
                "display_filter": g.get("display_filter") or "",
            }
        )
        emit("stage", stage="package", point=g["name"], i=gi + 1, n=len(spec["groups"]))
    shutil.rmtree(out / PARTS, ignore_errors=True)
    shutil.rmtree(out / TMP, ignore_errors=True)

    counts = (
        {t: label_counts(totals[t], order, default) for t in wanted if totals[t]} if labeled else {}
    )
    if labeled:
        (out / "labels.json").write_text(
            json.dumps(
                {
                    "labels": [*order, default],
                    "counts": counts,
                    "tiers": dict(tiers),
                    "groups": {
                        g["folder"]: {"counts": g["counts"], "tiers": g["tiers"]} for g in group_out
                    },
                },
                indent=2,
            )
        )
        files.append(
            {
                "name": "labels.json",
                "rows": None,
                "description": "The labels (priority order), rows per label, table and group, "
                "how flows were labelled",
            }
        )
    caveats = list(spec.get("caveats") or [])
    if any(len(g["points"]) > 1 for g in spec["groups"]):
        caveats.append(
            "A flow that crosses several capture points appears once per point "
            "(see capture_point); deduplicate before training on all of them."
        )
    if outputs["flows"]:
        caveats.append(
            "Flows are cut where the build starts a new batch of a capture point's "
            "packets (about every "
            f"{int(spec.get('batch_bytes') or BATCH_BYTES) // (1024 * 1024)} MB), as long "
            "flows are cut by NFStream's active timeout."
        )
    book = AddressBook(spec["addresses"])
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
        groups=group_out,
        versions=spec.get("versions") or {},
        caveats=caveats + warnings,
    )
    (out / "manifest.json").write_text(json.dumps(m, indent=2, default=str))
    ext = "csv" if "csv" in formats else "parquet"
    doc_tables = {f"{name}.{ext}": cols for name, cols in tables_doc.items()}
    (out / "README.md").write_text(readme(m, doc_tables))
    files = [
        {
            "name": "README.md",
            "rows": None,
            "description": "What this dataset is: groups, files, timeline, labels and every column",
        },
        {"name": "manifest.json", "rows": None, "description": "How it was made, machine-readable"},
        *files,
    ]
    rows: dict[str, int] = {}
    for g in group_out:
        for table, n in g["rows"].items():
            rows[table] = rows.get(table, 0) + n
    result = {
        "labeled": labeled,
        "files": files,
        "counts": counts,
        "labels": [*order, default] if labeled else [],
        "tiers": dict(tiers),
        "rows": rows,
        "groups": group_out,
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
        if spec.get("nice"):
            os.nice(int(spec["nice"]))
        build(spec)
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        emit("error", message=f"{type(exc).__name__}: {exc}")
        return 1
    emit("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
