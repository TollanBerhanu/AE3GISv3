"""AE3GIS backend — FastAPI application factory.

Run with ``uvicorn main:create_app --factory``. Tests call ``create_app`` with
their own ``Settings`` and a ``FakeEngine``; nothing happens at import time.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select

import catalog as node_catalog
from api import accounts as accounts_api
from api import agent as agent_api
from api import (
    background,
    benchmarks,
    captures,
    catalog,
    checkpoints,
    classroom,
    datasets,
    deployment,
    exercises,
    images,
    jobs,
    monitors,
    presets,
    registries,
    scenario,
    system,
    topologies,
    traffic,
    users,
    webui,
)
from api import pulse as pulse_api
from api.errors import install_error_handlers
from api.request_log import hide_tokens
from config import API_VERSION, Settings, get_settings
from db.migrations import head_revision, run_migrations
from db.models import Job
from db.session import make_engine, make_session_factory
from engine.base import DeploymentEngine, EngineState
from engine.fake import make_engine as make_deployment_engine
from services import accounts, backups, capture, demo, lessons, link_conditions, reconcile
from services import background as background_service
from services import benchmark as benchmark_service
from services import monitor as monitor_service
from services import pulse as pulse_service
from services import scenario as scenario_service
from services import traffic as traffic_service
from services.agent import mcp as agent_mcp
from services.agent import runner as agent_runner
from services.ai_student import AiStudent
from services.artifacts import ArtifactStore
from services.checkpoints import Checkpoints
from services.class_live import ClassLive
from services.datasets import build as dataset_build
from services.datasets import recording as dataset_recording
from services.deployment import register_handlers
from services.exercise_runs import ExerciseRuns
from services.images import ImageManager
from services.joblogs import JobLogStore
from services.jobs import JobRunner, interrupted_saves, recover_stale_jobs
from services.live import LiveHub
from services.registries import RegistryManager
from services.sources import Sources
from services.submissions import Submissions
from services.terminals import Terminals

# Job kinds whose artifacts are kept until deleted, never garbage-collected
# (datasets: a recording's pcaps and ledger, a build's tables).
KEPT_ARTIFACT_KINDS: tuple[str, ...] = ("dataset_record", "dataset_build")

# Job kinds cancelled (rather than awaited) at shutdown.
SHUTDOWN_CANCEL_KINDS: tuple[str, ...] = (
    "build",
    "sync_source",
    "sync_registry",
    "benchmark",
    "dataset_build",
)
# Open-ended job kinds stopped at shutdown: they keep what they recorded, and a
# restart (or a dev reload) does not wait on a capture that runs for hours.
SHUTDOWN_STOP_KINDS: tuple[str, ...] = (
    "capture",
    "traffic",
    "monitor",
    "scenario",
    "background",
    "dataset_record",
    "pulse",
    "agent",
)

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, engine: DeploymentEngine | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level.upper())
    hide_tokens()
    settings.ensure_dirs()
    settings.ensure_instance_id()

    backups.before_upgrade(settings, head=head_revision())
    run_migrations(settings.database_url)
    session_factory = make_session_factory(make_engine(settings.database_url))
    with session_factory() as db:
        accounts.bootstrap_admin(db, settings)
        accounts.purge_expired_sessions(db)
    engine = engine or make_deployment_engine(
        settings.engine, docker_timeout_s=settings.docker_timeout_s
    )
    logs = JobLogStore(settings.job_logs_dir, max_bytes=settings.job_log_max_bytes)
    artifacts = ArtifactStore(settings.artifacts_dir)
    runner = JobRunner(session_factory, engine, logs)
    runner.artifacts = artifacts
    runner.settings = settings
    runner.live = LiveHub()
    register_handlers(runner)
    capture.register(runner)
    traffic_service.register(runner)
    monitor_service.register(runner)
    benchmark_service.register(runner)
    scenario_service.register(runner)
    background_service.register(runner)
    link_conditions.register(runner)
    dataset_recording.register(runner)
    dataset_build.register(runner)
    agent_runner.register(runner)
    pulse = pulse_service.register(runner)
    runner.checkpoints = Checkpoints(
        settings.checkpoints_dir, runner, limit=settings.max_checkpoints
    )
    runner.checkpoints.register()
    runner.submissions = Submissions(settings.submissions_dir, runner)
    runner.submissions.register()
    runner.exercises = ExerciseRuns(runner)
    runner.ai_student = AiStudent(runner)
    runner.classes = ClassLive(runner)
    runner.terminals = Terminals()
    image_manager = ImageManager(settings, runner, Sources(settings, node_catalog.sources()))
    image_manager.register()
    runner.images = image_manager
    registry_manager = RegistryManager(settings, runner)
    registry_manager.register()
    # The catalog in effect: built-in + what each registry's last sync loaded
    # (from the DB only; syncing is always explicit).
    registry_manager.apply_overlay()

    # The agent's tools over MCP; it reads the same pieces as app.state.
    mcp_endpoint = agent_mcp.McpEndpoint(
        SimpleNamespace(
            settings=settings, session_factory=session_factory, engine=engine, runner=runner
        )
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with mcp_endpoint.running(), _lifespan(app):
            yield

    @asynccontextmanager
    async def _lifespan(app: FastAPI):
        runner.bind_loop(asyncio.get_running_loop())
        ok, detail = await engine.is_available()
        (log.info if ok else log.warning)("Deployment engine '%s': %s", engine.name, detail)
        cut_off = interrupted_saves(session_factory)
        stale = recover_stale_jobs(session_factory)
        if stale:
            log.warning("Failed %d job(s) left running by a previous process", stale)
        registry_manager.ensure_defaults(settings.default_registry_list)
        logs.gc(settings.job_log_retention_days)
        with session_factory() as db:
            kept = set(db.scalars(select(Job.id).where(Job.kind.in_(KEPT_ARTIFACT_KINDS))))
        artifacts.gc(settings.artifact_retention_days, keep=kept)
        if ok:
            for state in cut_off:
                try:
                    if n := await engine.end_interrupted_save(EngineState.from_dict(state)):
                        log.warning("%d node(s) were still paused for a save; they go on", n)
                except Exception as exc:  # pragma: no cover - environment dependent
                    log.warning("A lab may still be paused for a save: %s", exc)
            # Capture/traffic jobs of a previous process were just failed; their
            # sidecars (this backend's, by owner label) go too.
            try:
                removed = await engine.remove_sidecars(owner=settings.instance_id)
                if removed:
                    log.warning("Removed %d sidecar(s) left by a previous process", removed)
            except Exception as exc:  # pragma: no cover - environment dependent
                log.warning("Sidecar sweep skipped: %s", exc)
            try:
                with session_factory() as db:
                    summary = await reconcile.apply(db, engine)
                if summary["reset"] or summary["orphans"]:
                    log.warning("Reconcile: %s", summary)
            except Exception as exc:  # pragma: no cover - environment dependent
                log.warning("Startup reconcile skipped: %s", exc)
            # Lesson copies retired before a restart: destroy and delete them.
            if retired := lessons.resume(runner, engine):
                log.info("Settling %d retired lesson cop(ies)", retired)
        longest_pause = timedelta(minutes=settings.class_pause_max_minutes)
        always = [
            asyncio.create_task(backups.daily(settings), name="daily-backup"),
            asyncio.create_task(runner.classes.watch(longest_pause), name="class-pauses"),
        ]
        if settings.demo:
            demo.start(runner)
            always.append(asyncio.create_task(demo.attend(runner), name="demo-class"))
        yield
        for task in always:
            task.cancel()
        runner.exercises.cancel_all()
        runner.ai_student.cancel_all()
        await runner.terminals.shutdown()
        # Long builds are cancelled rather than awaited, so a restart (or a dev
        # reload) does not hang on them; everything else finishes.
        await runner.shutdown(cancel_kinds=SHUTDOWN_CANCEL_KINDS, stop_kinds=SHUTDOWN_STOP_KINDS)

    app = FastAPI(
        title="AE3GIS API",
        version=API_VERSION,
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.engine = engine
    app.state.runner = runner
    app.state.images = image_manager
    app.state.registries = registry_manager
    app.state.artifacts = artifacts
    app.state.live = runner.live
    app.state.pulse = pulse
    app.state.terminals = runner.terminals
    app.state.login_limiter = accounts.LoginLimiter()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=settings.cors_origin_list != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_error_handlers(app)
    for r in (
        accounts_api.router,
        classroom.router,
        users.router,
        topologies.router,
        deployment.router,
        checkpoints.router,
        jobs.router,
        captures.router,
        traffic.router,
        scenario.router,
        background.router,
        exercises.router,
        datasets.router,
        pulse_api.router,
        webui.router,
        monitors.router,
        benchmarks.router,
        images.router,
        registries.router,
        system.router,
        catalog.router,
        presets.router,
        agent_api.router,
    ):
        app.include_router(r)
    app.add_route(
        agent_mcp.PATH, mcp_endpoint, methods=["GET", "POST", "DELETE"], include_in_schema=False
    )
    return app
