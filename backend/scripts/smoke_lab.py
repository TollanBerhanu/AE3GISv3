"""One real lab from start to finish, against a running AE3GIS on this Docker host.

Makes a topology from a preset, deploys it, pings across its subnets, solves and
checks its exercises ("Test this exercise"), destroys it, and looks at Docker itself
for anything left behind. CI runs it after ``./start.sh --prod``:

    AE3GIS_ADMIN_PASSWORD=… python backend/scripts/smoke_lab.py --url http://127.0.0.1:3000

Standard library only, so it runs without the backend's packages. It touches only the
lab it made, and exits with 1 when something is wrong.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

PING = ("host-a", "10.0.2.5")  # two-subnet-demo: from Subnet A through both routers


class Failed(Exception):
    pass


class Api:
    def __init__(self, url: str) -> None:
        self.base = url.rstrip("/") + "/api/v1"
        self.token: str | None = None

    def __call__(self, method: str, path: str, body: Any = None) -> Any:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base + path, method=method, data=data, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                raw = response.read()
        except urllib.error.HTTPError as err:
            raise Failed(f"{method} {path}: {err.code} {err.read().decode()[:400]}") from err
        return json.loads(raw) if raw else None

    def finish(self, job: dict[str, Any], within: float) -> dict[str, Any]:
        """Wait for a job; its log goes into the error when it fails."""
        end = time.monotonic() + within
        while job["status"] in ("queued", "running"):
            if time.monotonic() > end:
                raise Failed(f"{job['kind']} did not end within {within:.0f} s")
            time.sleep(1)
            job = self("GET", f"/jobs/{job['id']}")
        if job["status"] != "succeeded":
            log = self("GET", f"/jobs/{job['id']}/log")
            raise Failed(f"{job['kind']} {job['status']}: {job.get('error')}\n{json.dumps(log)}")
        return job


def docker(what: str, lab_hash: str) -> list[str]:
    """The lab's containers or networks, asked of Docker and not of AE3GIS."""
    command = ["docker", what, "ls", "--filter", f"label=lab_hash={lab_hash}"]
    command += ["--format", "{{.Names}}" if what == "container" else "{{.Name}}"]
    if what == "container":
        command.append("--all")
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.split()


def say(text: str) -> None:
    print(text, flush=True)


def check_exercise(api: Api, topology: str, exercise: dict[str, Any]) -> None:
    body = {"setup": {"steps": [], "traffic": []}, **exercise}
    api("POST", f"/topologies/{topology}/exercise-test", body)
    end = time.monotonic() + 300
    while (test := api("GET", f"/topologies/{topology}/exercise-test"))["running"]:
        if time.monotonic() > end:
            raise Failed(f"“{exercise['title']}” was still being tested after 5 minutes")
        time.sleep(1)
    checks = {g["id"] for g in exercise["goals"] if g["kind"] == "check"}
    wrong = []
    for goal in test["goals"]:
        say(f"  {goal['status']:>7}  {goal['id']}  {goal['message']}")
        # A goal that the lab doesn't settle (a written answer) has nothing to run.
        if goal["status"] != "ok" and not (
            goal["status"] == "skipped" and goal["id"] not in checks
        ):
            wrong.append(goal["id"])
    if test.get("problem") or wrong:
        raise Failed(f"“{exercise['title']}”: {test.get('problem') or ', '.join(wrong)}")


def remove(api: Api, topology: str) -> None:
    api.finish(api("POST", f"/topologies/{topology}/destroy"), within=300)
    api("DELETE", f"/topologies/{topology}")


def run(api: Api, preset: str) -> None:
    topology = api("POST", f"/presets/{preset}/load")["id"]
    lab_hash = ""
    try:
        started = time.monotonic()
        api.finish(api("POST", f"/topologies/{topology}/deploy"), within=600)
        labs = api("GET", "/system/labs")["labs"]
        lab_hash = next(lab["lab_hash"] for lab in labs if lab["topology_id"] == topology)
        containers, networks = docker("container", lab_hash), docker("network", lab_hash)
        if not containers or not networks:
            raise Failed("The lab is deployed, but Docker has no containers or networks of it")
        say(
            f"Deployed in {time.monotonic() - started:.0f} s: "
            f"{len(containers)} containers, {len(networks)} networks"
        )
        if preset == "two-subnet-demo":
            node, address = PING
            step = {"name": "ping", "containerId": node, "script": f"ping -c 3 -W 2 {address}"}
            path = f"/topologies/{topology}/scenario/run"
            job = api.finish(api("POST", path, {"steps": [step]}), within=60)
            # The run is a success once it has run; the step says how it went.
            ping = api("GET", f"/scenario/runs/{job['id']}")["result"]["steps"][0]
            if ping["exit_code"] != 0:
                raise Failed(f"{node} can't reach {address}:\n{ping['stdout']}{ping['stderr']}")
            say(f"{node} reaches {address} in the other subnet")
        for exercise in api("GET", f"/presets/{preset}").get("exercises", []):
            say(f"Exercise “{exercise['title']}”")
            check_exercise(api, topology, exercise)
    except Exception:
        try:
            remove(api, topology)
        except Exception as err:  # what went wrong first is what matters
            say(f"Couldn't clean up either: {err}")
        raise
    remove(api, topology)
    left = docker("container", lab_hash) + docker("network", lab_hash)
    if left:
        raise Failed(f"Left behind after the lab was destroyed: {', '.join(left)}")
    say("Destroyed; no container or network of it is left")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://127.0.0.1:3000", help="where AE3GIS answers")
    ap.add_argument("--preset", default="two-subnet-demo")
    ap.add_argument("--user", default=os.environ.get("AE3GIS_ADMIN_USERNAME") or "admin")
    args = ap.parse_args()
    api = Api(args.url)
    try:
        if password := os.environ.get("AE3GIS_ADMIN_PASSWORD"):
            login = {"username": args.user, "password": password}
            api.token = api("POST", "/auth/login", login)["token"]
        run(api, args.preset)
    except (Failed, OSError, subprocess.CalledProcessError) as err:
        say(f"Failed: {err}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
