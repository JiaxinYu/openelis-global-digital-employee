from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Request, Response

from app.analytics.exporter import ExportArtifactStore
from app.analytics.templates import AnalyticsEngine
from app.api.orchestrator import AgentOrchestrator
from app.api.guard_routes import machine_router as guard_machine_router, router as guard_router
# [login-audit:begin import]
from app.api.session_alert_routes import router as session_alert_router
# [login-audit:end import]
from app.api.rating_routes import router as rating_admin_router, user_router as rating_user_router
from app.api.routes import router as internal_v1_router
from app.audit.oe_audit import init_oe_audit
from app.core.config import Settings, get_settings
from app.core.errors import generate_request_id, register_exception_handlers
from app.core.logging import configure_logging, metrics_registry
from app.core.privacy import validate_bridge_secret_on_startup, validate_privacy_mode_on_startup
from app.db.session import init_db_manager
from app.hitl.manager import HITLManager
from app.llm.factory import create_llm_provider
from app.maintenance.kb_retention import RetentionPurger
from app.scheduler.service import SchedulerService

logger = logging.getLogger(__name__)


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    # FR-006.2: Fail-Closed startup validation when DEPLOYMENT_PRIVACY_MODE=local_only
    validate_privacy_mode_on_startup(cfg)

    db_manager = init_db_manager(cfg)
    oe_audit = init_oe_audit(cfg)
    export_store = ExportArtifactStore(cfg)
    analytics = AnalyticsEngine(cfg, db_manager.clinlims_ro_engine, export_store)
    scheduler = SchedulerService(cfg, db_manager, analytics)
    hitl = HITLManager(cfg, scheduler)
    llm_provider = create_llm_provider(cfg)
    orchestrator = AgentOrchestrator(cfg, llm_provider, analytics, hitl)
    # kb-retention 1214: own thread, independent of ENABLE_SCHEDULER / LOCAL_KB_ENABLED (LOCAL_KB_PURGE_ENABLED=false is the only off switch)
    kb_purger = RetentionPurger(cfg, db_manager.create_session, db_manager.agent_engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings is None:        # production path (module-level `app`, settings from the environment); callers that pass explicit Settings (tests) are not checked
            validate_bridge_secret_on_startup(cfg)
        scheduler.start()
        kb_purger.start()
        logger.info(
            "Digital MT service started",
            extra={
                "extra_data": {
                    "llm_provider": cfg.llm_provider,
                    "privacy_mode": cfg.deployment_privacy_mode,
                    "scheduler_enabled": cfg.enable_scheduler,
                }
            },
        )
        # hide-model 1212 (review M5): a switched-off disclosure layer must be visible to the operator, like DE_OUTPUT_GUARD=off
        from app.privacy.disclosure_guard import input_mode as _disclosure_input_mode
        _dg = str(getattr(cfg, "de_disclosure_guard", "enforce") or "enforce").strip().lower()
        _di = _disclosure_input_mode(getattr(cfg, "de_disclosure_input", "on"))
        if _dg == "off":
            logger.warning("DE_DISCLOSURE_GUARD=off: replies are NOT checked for assistant disclosure (model / vendor / system prompt / tools)")
        elif _dg == "shadow":
            logger.warning("DE_DISCLOSURE_GUARD=shadow: a reply that discloses the assistant is audited but still SENT to the user")
        if _di == "off":
            logger.warning("DE_DISCLOSURE_INPUT=off: questions about the assistant itself are NOT refused on the input side")
        elif _di == "shadow":
            logger.warning("DE_DISCLOSURE_INPUT=shadow: questions about the assistant itself are audited (would-refuse) but still go to the model")
        try:
            yield
        finally:
            kb_purger.stop()
            scheduler.shutdown()
            db_manager.dispose()
            oe_audit.dispose()

    # hide-model 1212: the interactive API docs / schema are off unless DE_EXPOSE_DOCS=true (development)
    docs = bool(getattr(cfg, "de_expose_docs", False))
    app = FastAPI(
        title="OpenELIS Global Digital MT Service",
        version=cfg.app_version,
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )

    # Attach services on app.state for clean dependency access and testability
    app.state.settings = cfg
    app.state.db_manager = db_manager
    app.state.oe_audit = oe_audit
    app.state.export_store = export_store
    app.state.analytics = analytics
    app.state.scheduler = scheduler
    app.state.kb_purger = kb_purger
    app.state.hitl = hitl
    app.state.llm_provider = llm_provider
    app.state.orchestrator = orchestrator

    if settings is not None:
        app.dependency_overrides[get_settings] = lambda: cfg

    register_exception_handlers(app)

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or generate_request_id()
        request.state.request_id = request_id
        t0 = time.monotonic()
        metrics_registry.inc("http_requests_total")
        try:
            response = await call_next(request)
        except Exception:
            metrics_registry.inc("http_errors_total")
            raise
        duration_ms = int((time.monotonic() - t0) * 1000)
        if response.status_code >= 400:
            metrics_registry.inc("http_errors_total")
        response.headers["X-Request-Id"] = request_id
        logger.info(
            "HTTP request completed",
            extra={
                "request_id": request_id,
                "user_id": getattr(request.state, "user_id", None),
                "duration_ms": duration_ms,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
            },
        )
        return response

    @app.get("/health")
    async def public_health():
        db_ok = db_manager.check_health()
        return {
            "status": "ok" if db_ok else "degraded",
            "service": cfg.app_name,
            "version": cfg.app_version,
            "database_ok": db_ok,                         # hide-model 1212: no model / vendor / privacy-mode values here (administrators: /internal/v1/admin/assistant/runtime)
        }

    @app.get("/metrics")
    async def prometheus_metrics():
        return Response(
            content=metrics_registry.render_prometheus(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    app.include_router(internal_v1_router)
    app.include_router(guard_router)
    app.include_router(guard_machine_router)
    # [login-audit:begin include]
    app.include_router(session_alert_router)
    # [login-audit:end include]
    app.include_router(rating_user_router)
    app.include_router(rating_admin_router)
    return app


app = create_app()
