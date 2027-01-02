# AE3GIS's own tools

| Script | What it does |
|---|---|
| `backup.py` | Lists, makes and restores copies of the database ([docs/HOSTING.md](../../docs/HOSTING.md)) |
| `export_openapi.py` | Writes `backend/openapi.json` from the app; `--check` is a CI gate |
| `smoke_lab.py` | Deploys one real lab on a running AE3GIS, checks it and destroys it (CI gate) |
| `bench_suite.py`, `bench.py`, `run_baseline.py` | Benchmarks: whole suites (`./bench.sh`), one spec, the baseline ([docs/benchmarks](../../docs/benchmarks/README.md)) |

Commands for devices belong in a tutorial, a scenario or an exercise's setup, not here.
