from __future__ import annotations

import sys

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlmodel import Session
from app.branding import PRODUCT_CODE

from app.api import (
    agents,
    auth,
    channels,
    clipforge,
    chat,
    desktop_updates,
    desktop_storage,
    feedback,
    general_skills,
    knowledge,
    knowledge_bases,
    memories,
    mock,
    model_configs,
    persona,
    scheduled_tasks,
    sessions,
    subscription,
    shop_sync,
    shop_mcp,
    skills,
    tools,
    traces,
    ui_config,
)
from app.async_jobs import shutdown_async_jobs
from app.channels import start_channel_services, stop_channel_services
from app.config import get_settings
from app.db import engine, init_db
from app.db.seed import seed_demo_data
from app.licensing import worker as license_worker
from app.paths import is_frozen
from app.scheduled_tasks.worker import start_background_worker, stop_background_worker
from app.shop_sync.worker import start_packaged_worker, stop_packaged_worker

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    with Session(engine) as db:
        seed_demo_data(db)
    license_worker.start()
    start_background_worker()
    desktop_updates.start_auto_updates()
    start_channel_services()
    if sys.platform in ("win32", "darwin") and is_frozen():
        start_packaged_worker()
    shop_mcp.publish_discovery(app)


@app.on_event("shutdown")
def on_shutdown() -> None:
    clipforge.engine.stop()
    shop_mcp.remove_discovery(app)
    if sys.platform in ("win32", "darwin") and is_frozen():
        stop_packaged_worker()
    stop_channel_services()
    desktop_updates.stop_auto_updates()
    license_worker.stop()
    stop_background_worker()
    shutdown_async_jobs()


@app.get("/api/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok", "app": PRODUCT_CODE}


app.include_router(chat.router)
app.include_router(agents.chat_router)
app.include_router(ui_config.chat_router)
app.include_router(auth.router)
app.include_router(subscription.router)
app.include_router(agents.scope_router)
app.include_router(agents.enterprise_router)
app.include_router(general_skills.router)
app.include_router(knowledge_bases.router)
app.include_router(knowledge.router)
app.include_router(skills.router)
app.include_router(model_configs.router)
app.include_router(memories.router)
app.include_router(feedback.router)
app.include_router(persona.router)
app.include_router(scheduled_tasks.enterprise_router)
app.include_router(scheduled_tasks.chat_router)
app.include_router(scheduled_tasks.chat_draft_router)
app.include_router(ui_config.enterprise_router)
app.include_router(channels.router)
app.include_router(tools.router)
app.include_router(tools.mcp_router)
app.include_router(sessions.router)
app.include_router(shop_sync.router)
app.include_router(shop_mcp.router)
app.include_router(desktop_updates.router)
app.include_router(desktop_storage.router)
app.include_router(clipforge.router)
app.include_router(traces.router)
app.include_router(mock.router)
