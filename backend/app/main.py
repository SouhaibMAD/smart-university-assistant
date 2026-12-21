from contextlib import asynccontextmanager

from fastapi import FastAPI
from prometheus_fastapi_instrumentator import Instrumentator

from app.api.routes import auth, chat, conversations, documents, health, internal
from app.db.session import init_db


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Smart University Assistant",
    description="Assistant RAG pour l'information universitaire.",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(documents.router)
app.include_router(chat.router)
app.include_router(conversations.router)
app.include_router(internal.router)

# GET /metrics : métriques HTTP (latence, codes) + compteurs métier (app/core/metrics.py).
# Paliers de latence de http_request_duration_seconds (par route) : par défaut 0,1/0,5/1 s,
# ce qui plafonne le P95 à 1 s. /chat dure plusieurs secondes : il faut des paliers jusqu'à 30 s
# pour que l'alerte « P95 de /chat > 3 s » (Grafana, partie 10) puisse se déclencher.
Instrumentator().instrument(
    app, latency_lowr_buckets=(0.1, 0.5, 1, 2, 3, 5, 10, 30)
).expose(app)
