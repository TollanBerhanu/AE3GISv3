"""Named checkpoints: save a running lab, go back, delete, and what stays or goes."""

from __future__ import annotations

import copy
import subprocess

import pytest

from domain import saved_state
from services import deployment
from tests.conftest import TWO_SUBNETS


class Lab:
    """One topology's checkpoint calls, each waiting for its job."""

    def __init__(self, client, wait_jobs, tid: str, engine, headers=None) -> None:
        self.client, self.wait, self.tid, self.engine = client, wait_jobs, tid, engine
        self.headers = headers or {}
        self.url = f"/api/v1/topologies/{tid}"

    def call(self, method: str, path: str = "", **kw):
        return self.client.request(method, self.url + path, headers=self.headers, **kw)

    def job(self, path: str, **kw) -> dict:
        r = self.call("POST", path, **kw)
        assert r.status_code == 202, r.text
        self.wait()
        return self.client.get(f"/api/v1/jobs/{r.json()['id']}", headers=self.headers).json()

    def deploy(self) -> None:
        assert self.job("/deploy")["status"] == "succeeded"

    def save(self, name: str) -> dict:
        done = self.job("/checkpoints", json={"name": name})
        assert done["status"] == "succeeded", done
        return next(c for c in self.list() if c["id"] == done["result"]["checkpoint_id"])

    def restore(self, checkpoint: dict, *, save: bool = False) -> dict:
        return self.job(f"/checkpoints/{checkpoint['id']}/restore?save={str(save).lower()}")

    def list(self) -> list[dict]:
        return self.call("GET", "/checkpoints").json()

    def names(self) -> list[str]:
        return [c["name"] for c in self.list()]

    def record(self) -> dict:
        return self.call("GET").json()

    def edit(self, change) -> None:
        rec = self.record()
        data = copy.deepcopy(rec["data"])
        change(data)
        body = {"name": rec["name"], "data": data, "version": rec["version"]}
        assert self.call("PUT", json=body).status_code == 200

    def running_images(self) -> dict[str, str]:
        (lab,) = self.engine.labs.values()
        return {n.id: n.image for n in lab.plan.nodes}


@pytest.fixture
def lab(client, topology, wait_jobs, fake_engine) -> Lab:
    out = Lab(client, wait_jobs, topology["id"], fake_engine)
    out.deploy()
    return out


def _drop_host_b(data: dict) -> None:
    subnet = data["sites"][0]["subnets"][1]
    subnet["containers"] = [c for c in subnet["containers"] if c["id"] != "hB"]
    subnet["connections"] = [c for c in subnet["connections"] if c["to"] != "hB"]


def test_saving_leaves_the_lab_running(lab):
    before = lab.running_images()
    point = lab.save("  Clean install ")
    assert point["name"] == "Clean install" and point["nodes"] == 6
    assert lab.record()["status"] == "deployed"
    assert lab.running_images() == before
    # Resume is about the last save & destroy; a checkpoint does not change it.
    assert lab.record()["saved"] is None


def test_going_back_brings_the_design_and_the_nodes(lab):
    lab.edit(lambda d: d.update(tutorials=[{"id": "t1", "title": "Old"}]))
    point = lab.save("Clean")
    refs = set(lab.engine.snapshots)
    lab.edit(_drop_host_b)
    lab.edit(lambda d: d.update(tutorials=[{"id": "t1", "title": "New"}]))
    version = lab.record()["version"]

    done = lab.restore(point)
    assert done["status"] == "succeeded", done
    steps = [s["name"] for s in done["steps"]]
    assert steps == ["stop", "undeploy", "validate", "images", "plan", "deploy", "verify"]
    assert set(lab.running_images().values()) == refs
    rec = lab.record()
    assert rec["status"] == "deployed" and rec["version"] == version + 1
    assert rec["data"]["sites"] == TWO_SUBNETS["sites"]
    assert rec["data"]["tutorials"][0]["title"] == "New"
    # The lab's age counts from the restore, so earlier runs read as an earlier lab's.
    runtime = lab.call("GET", "/runtime").json()
    assert runtime["deployed_at"] and runtime["deployed_at"][:19] == done["finished_at"][:19]


def test_the_same_checkpoint_works_again_after_a_destroy(lab):
    point = lab.save("Clean")
    refs = set(lab.engine.snapshots)
    lab.restore(point)
    lab.job("/destroy")
    assert lab.names() == ["Clean"] and lab.record()["saved"] is None
    assert set(lab.engine.snapshots) == refs
    assert lab.restore(point)["status"] == "succeeded"
    assert set(lab.running_images().values()) == refs


def test_going_back_removes_a_node_the_engine_missed(lab, monkeypatch):
    point = lab.save("Clean")
    monkeypatch.setattr(deployment, "DESTROY_RETRY_S", (0.0, 0.0, 0.0))
    real, calls = lab.engine.destroy, []

    async def destroy(state):
        calls.append(1)
        if len(calls) > 1:
            await real(state)

    monkeypatch.setattr(lab.engine, "destroy", destroy)
    done = lab.restore(point)
    assert done["status"] == "succeeded", done["error"]
    assert len(calls) == 2


def test_save_first_keeps_the_current_lab(lab):
    clean = lab.save("Clean")
    lab.edit(_drop_host_b)
    done = lab.restore(clean, save=True)
    assert [s["name"] for s in done["steps"]][:3] == ["stop", "save", "undeploy"]
    assert lab.names() == ['Before "Clean"', "Clean"]
    lab.restore(lab.list()[0])
    assert len(lab.record()["data"]["sites"][0]["subnets"][1]["containers"]) == 2


def test_save_first_without_a_lab_keeps_the_saved_state(lab):
    clean = lab.save("Clean")
    lab.job("/destroy?save=true")
    refs = {r for r in lab.engine.snapshots if r not in _refs_of(lab, clean)}
    assert lab.restore(clean, save=True)["status"] == "succeeded"
    before = lab.list()[0]
    assert before["name"] == 'Before "Clean"' and before["nodes"] == 6
    assert set(_refs_of(lab, before)) == refs <= set(lab.engine.snapshots)


def test_going_back_without_saving_drops_the_saved_state(lab):
    clean = lab.save("Clean")
    lab.job("/destroy?save=true")
    lab.restore(clean)
    assert set(lab.engine.snapshots) == set(_refs_of(lab, clean))


def _refs_of(lab: Lab, checkpoint: dict) -> list[str]:
    store = lab.client.app.state.runner.checkpoints
    return saved_state.refs(store.get(lab.tid, checkpoint["id"])["saved"])


def test_a_failed_save_changes_nothing(lab):
    clean = lab.save("Clean")
    lab.engine.fail_snapshot = RuntimeError("disk full")
    assert lab.job("/checkpoints", json={"name": "Second"})["status"] == "failed"
    version = lab.record()["version"]
    assert lab.restore(clean, save=True)["status"] == "failed"
    assert lab.names() == ["Clean"]
    rec = lab.record()
    assert rec["status"] == "deployed" and rec["version"] == version
    assert len(lab.engine.labs) == 1


def test_a_failed_deploy_leaves_the_checkpoint_to_resume(lab):
    clean = lab.save("Clean")
    lab.engine.fail_deploy = RuntimeError("no address pool")
    assert lab.restore(clean)["status"] == "failed"
    rec = lab.record()
    assert rec["status"] == "error" and rec["saved"]["nodes"] == 6
    lab.engine.fail_deploy = None
    lab.deploy()
    assert set(lab.running_images().values()) == set(_refs_of(lab, clean))


def test_nodes_whose_image_is_gone_start_fresh_and_say_so(lab):
    clean = lab.save("Clean")
    ref = next(r for r, node in lab.engine.snapshots.items() if node == "hA")
    lab.engine.built.pop(ref)
    done = lab.restore(clean)
    assert done["status"] == "succeeded" and done["result"] == {"fresh": ["hA"]}


def test_deleting_removes_its_images(lab):
    clean, second = lab.save("Clean"), lab.save("Second")
    refs = set(_refs_of(lab, clean))
    assert lab.call("DELETE", f"/checkpoints/{clean['id']}").status_code == 204
    assert lab.names() == ["Second"]
    assert not refs & set(lab.engine.snapshots)
    assert set(_refs_of(lab, second)) == set(lab.engine.snapshots)
    assert lab.call("DELETE", f"/checkpoints/{clean['id']}").status_code == 404


def test_images_of_a_deleted_checkpoint_go_once_the_lab_stops_using_them(lab):
    clean = lab.save("Clean")
    lab.restore(clean)
    assert lab.call("DELETE", f"/checkpoints/{clean['id']}").status_code == 204
    assert len(lab.engine.snapshots) == 6  # the running lab is made of them
    lab.job("/destroy")
    assert lab.engine.snapshots == {}


def test_deploying_fresh_keeps_the_checkpoint(lab):
    clean = lab.save("Clean")
    lab.engine.fail_deploy = RuntimeError("boom")
    lab.restore(clean)
    lab.engine.fail_deploy = None
    assert lab.call("DELETE", "/saved-state").status_code == 204
    assert set(_refs_of(lab, clean)) == set(lab.engine.snapshots)


def test_deleting_the_topology_removes_everything(lab, app):
    lab.save("Clean")
    lab.job("/destroy?save=true")
    assert len(lab.engine.snapshots) == 12
    assert lab.call("DELETE").status_code == 204
    assert lab.engine.snapshots == {}
    assert not (app.state.settings.checkpoints_dir / lab.tid).exists()


def test_refusals(lab, app):
    clean = lab.save("Clean")
    assert lab.call("POST", "/checkpoints", json={"name": "  "}).status_code == 422
    assert lab.call("POST", "/checkpoints/nope/restore").status_code == 404

    app.state.runner.checkpoints.limit = 1
    for path, body in (
        ("/checkpoints", {"name": "More"}),
        (f"/checkpoints/{clean['id']}/restore?save=true", None),
    ):
        r = lab.call("POST", path, json=body)
        assert r.status_code == 409 and r.json()["code"] == "checkpoint_limit"

    lab.job("/destroy")
    r = lab.call("POST", "/checkpoints", json={"name": "Down"})
    assert r.status_code == 409 and r.json()["code"] == "bad_state"


def test_a_checkpoint_that_cannot_deploy_is_refused_before_anything_stops(lab):
    lab.edit(lambda d: d["sites"][0]["subnets"][0].update(cidr="nonsense"))
    broken = lab.save("Broken")
    r = lab.call("POST", f"/checkpoints/{broken['id']}/restore")
    assert r.status_code == 422 and r.json()["code"] == "validation_failed"
    assert lab.record()["status"] == "deployed"


def test_students_checkpoint_their_own_copy(classroom, fake_engine):
    lesson = classroom.create(classroom.admin)
    url = f"/api/v1/topologies/{lesson['id']}"
    classroom.client.put(f"{url}/published", json={"published": True}, headers=classroom.admin)
    alice = classroom.student("alice")
    mine = classroom.client.post(f"{url}/copy", headers=alice).json()
    lab = Lab(classroom.client, classroom.wait, mine["id"], fake_engine, alice)
    lab.deploy()
    point = lab.save("Before the attack")

    # The lesson moves on and alice resets to it; her checkpoint is still hers,
    # and going back shows that there is a newer version again.
    newer = copy.deepcopy(TWO_SUBNETS)
    _drop_host_b(newer)
    classroom.client.put(url, json={"name": "lab 2", "data": newer}, headers=classroom.admin)
    lab.job("/destroy")
    assert lab.call("POST", "/reset").status_code == 200
    assert lab.record()["update_available"] is False
    assert lab.restore(point)["status"] == "succeeded"
    assert lab.record()["update_available"] is True

    # Nobody else's: not the lesson's for a student, not alice's for bob.
    assert classroom.client.get(f"{url}/checkpoints", headers=alice).status_code == 403
    bob = classroom.student("bob")
    path = f"/api/v1/topologies/{mine['id']}/checkpoints"
    assert classroom.client.get(path, headers=bob).status_code == 404

    # Unpublishing removes the copy, its lab and its checkpoints.
    classroom.client.put(f"{url}/published", json={"published": False}, headers=classroom.admin)
    classroom.wait()
    assert fake_engine.labs == {} and fake_engine.snapshots == {}


def test_a_live_nodes_pid_files_are_only_out_of_the_way_during_the_commit(tmp_path):
    def sh(script: str) -> None:
        for d in ("/run", "/var/run", "/usr/local/apache2/logs"):
            script = script.replace(f" {d}", f" {tmp_path}{d}")
        script = script.replace(saved_state.RULES_PATH, f"{tmp_path}/rules")
        script = script.replace(saved_state.NFT_PATH, f"{tmp_path}/nft-rules")
        subprocess.run(["sh", "-c", script], check=True)

    run = tmp_path / "run"
    (run / "apache2").mkdir(parents=True)
    pid = run / "apache2" / "apache2.pid"
    pid.write_text("42")
    inode = pid.stat().st_ino

    sh(saved_state.PREPARE_SCRIPT)
    assert not list(run.rglob("*.pid"))
    sh(saved_state.FINISH_SCRIPT)
    assert pid.read_text() == "42" and pid.stat().st_ino == inode

    # In the image they stay out of the way, and booting it drops them.
    sh(saved_state.PREPARE_SCRIPT)
    sh(saved_state.RESTORE_COMMAND)
    assert [p for p in run.rglob("*") if p.is_file()] == []
