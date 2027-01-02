"""List, make and restore copies of the database (``services.backups``).

In the backend's container, from the folder with docker-compose.yml:

    docker compose exec backend python scripts/backup.py list
    docker compose exec backend python scripts/backup.py create
    docker compose stop backend
    docker compose run --rm --no-deps backend python scripts/backup.py restore <name>
    docker compose start backend
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import get_settings  # noqa: E402
from services import backups  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Copies of the AE3GIS database")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="the copies there are, newest first")
    sub.add_parser("create", help="make one now")
    put_back = sub.add_parser("restore", help="put one back (stop the backend first)")
    put_back.add_argument("name", help="a name from `list`, or a path to a copy")
    args = ap.parse_args(argv)
    settings = get_settings()
    where = settings.backups_dir

    if args.command == "list":
        copies = backups.listing(where)
        for b in copies:
            print(f"{b.path.name}  {b.made_at:%Y-%m-%d %H:%M} UTC  {b.size / 1e6:.1f} MB")
        if not copies:
            print(f"No copies in {where}")
        return 0
    if args.command == "create":
        print(backups.create(settings.database_path, where, backups.MANUAL).path)
        return 0
    path = where / args.name if (where / args.name).is_file() else Path(args.name)
    if not path.is_file():
        print(f"No such copy: {args.name} (see `list`)", file=sys.stderr)
        return 1
    try:
        before = backups.restore(path, settings.database_path, where)
    except (OSError, ValueError) as exc:
        print(f"Nothing was changed: {exc}", file=sys.stderr)
        return 1
    print(
        f"Restored {path.name}." + (f" What was there is in {before.path.name}." if before else "")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
