"""API v1 for the network, scenario catalog and dispatcher operations."""

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import text
from typing import Any, NoReturn

from apps.api.catalog import read_network, read_scenarios
from apps.api.database import SessionLocal, engine
from apps.api.runs import RunService
from apps.api.schemas import (
    AdvanceRequest, ApiError, Comparison, ComparisonCreate, ControlRequest,
    Decision, DecisionCreate, EventPage, Health, Network, RecommendationList,
    Run, RunCreate, RunMetrics, ScenarioCatalog, Snapshot,
)

app = FastAPI(
    title="Ак-Жар · диспетчерская API", version="1.0.0",
    responses={422: {"model": ApiError, "description": "Ошибка проверки запроса"}},
)
run_service = RunService()
PENDING: dict[int | str, dict[str, Any]] = {
    501: {"model": ApiError, "description": "Операция появится в A1–A5"}
}
ERRORS: dict[int | str, dict[str, Any]] = {
    404: {"model": ApiError}, 409: {"model": ApiError}, 422: {"model": ApiError}
}


@app.exception_handler(HTTPException)
async def http_error(_request, exc: HTTPException) -> JSONResponse:  # type: ignore[no-untyped-def]
    return JSONResponse(
        status_code=exc.status_code,
        content=ApiError(code=str(exc.status_code), message=str(exc.detail)).model_dump(),
    )


@app.exception_handler(RequestValidationError)
async def validation_error(_request, exc: RequestValidationError) -> JSONResponse:  # type: ignore[no-untyped-def]
    return JSONResponse(
        status_code=422,
        content=ApiError(
            code="VALIDATION_ERROR", message="Некорректные параметры запроса",
            details={"fields": [".".join(str(part) for part in error["loc"]) for error in exc.errors()]},
        ).model_dump(),
    )


def pending() -> NoReturn:
    raise HTTPException(501, "Операция ещё не реализована")


@app.get("/api/v1/health", response_model=Health, tags=["system"])
def health() -> Health:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return Health(status="ok", database="ok")
    except Exception:
        return Health(status="degraded", database="unavailable")


@app.get("/api/v1/network", response_model=Network, responses=PENDING, tags=["network"])
def network() -> Network:
    with SessionLocal() as session:
        return read_network(session)


@app.get("/api/v1/scenarios", response_model=ScenarioCatalog, responses=PENDING, tags=["scenarios"])
def scenarios() -> ScenarioCatalog:
    with SessionLocal() as session:
        return read_scenarios(session)


@app.post("/api/v1/runs", response_model=Run, status_code=201, responses={**PENDING, **ERRORS}, tags=["runs"])
def create_run(body: RunCreate) -> Run:
    with SessionLocal() as session:
        return run_service.create(body, session)


@app.post("/api/v1/runs/{run_id}/advance", response_model=Snapshot, responses={**PENDING, **ERRORS}, tags=["runs"])
def advance(run_id: str, body: AdvanceRequest) -> Snapshot:
    return run_service.advance(run_id, body.simulation_seconds)


@app.post("/api/v1/runs/{run_id}/control", response_model=Run, responses={**PENDING, **ERRORS}, tags=["runs"])
def control(run_id: str, body: ControlRequest) -> Run:
    return run_service.control(run_id, body)


@app.get("/api/v1/runs/{run_id}/snapshot", response_model=Snapshot, responses={**PENDING, **ERRORS}, tags=["runs"])
def snapshot(run_id: str) -> Snapshot:
    return run_service.snapshot(run_id)


@app.get(
    "/api/v1/runs/{run_id}/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}, "description": "SSE: id=sequence, event=run_event, data=RunEvent JSON. Last-Event-ID resumes after the given sequence."}, **PENDING, **ERRORS},
    tags=["runs"],
)
def stream(run_id: str, last_event_id: int | None = Header(default=None, alias="Last-Event-ID")) -> StreamingResponse:
    _ = last_event_id
    pending()


@app.get("/api/v1/runs/{run_id}/recommendations", response_model=RecommendationList, responses={**PENDING, **ERRORS}, tags=["recommendations"])
def recommendations(run_id: str) -> RecommendationList:
    return run_service.recommendations(run_id)


@app.post("/api/v1/runs/{run_id}/decisions", response_model=Decision, status_code=201, responses={**PENDING, **ERRORS}, tags=["decisions"])
def decision(run_id: str, body: DecisionCreate, idempotency_key: str = Header(alias="Idempotency-Key")) -> Decision:
    return run_service.decide(run_id, idempotency_key, body)


@app.get("/api/v1/runs/{run_id}/events", response_model=EventPage, responses={**PENDING, **ERRORS}, tags=["runs"])
def events(run_id: str, after: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=500)) -> EventPage:
    return run_service.events(run_id, after, limit)


@app.get("/api/v1/runs/{run_id}/metrics", response_model=RunMetrics, responses={**PENDING, **ERRORS}, tags=["runs"])
def metrics(run_id: str) -> RunMetrics:
    pending()


@app.post("/api/v1/comparisons", response_model=Comparison, status_code=201, responses={**PENDING, **ERRORS}, tags=["comparisons"])
def comparison(_body: ComparisonCreate) -> Comparison:
    pending()
