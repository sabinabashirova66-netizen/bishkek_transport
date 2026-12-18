"""API v1 for the network, scenario catalog and dispatcher operations."""

from asyncio import sleep
from datetime import UTC, datetime, timedelta
from os import getenv
from secrets import compare_digest, token_urlsafe
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import APIKeyCookie
from sqlalchemy import delete, text, update
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from apps.api.catalog import read_network, read_scenarios
from apps.api.database import SessionLocal, engine
from apps.api.experiment_groups import create_group, describe, execute_group
from apps.api.models import DriverAssignmentRecord, WorkspaceSessionRecord
from apps.api.run_catalog import page
from apps.api.runs import TERMINAL, RunInputError, RunService, require_run
from apps.api.schemas import (
    AdvanceRequest, ApiError, Comparison, ComparisonCreate, ControlRequest,
    Decision, DecisionCreate, DriverCommand, DriverCommandCreate, DemandEstimate, EventPage, ExperimentCreate, ExperimentGroup, Health, Network,
    RecommendationList, Run, RunCreate, RunMetrics, RunPage, RunStatus, ScenarioCatalog, Snapshot,
)

from apps.api.seed import insert_once
from apps.api.workspace import (
    DRIVER_BUSES, PASSWORD_SETTINGS, SESSION_COOKIE, SESSION_SECONDS, AssignmentRequest,
    Credentials, DriverView, Identity, PeerPosition, identity, token_hash,
)

app = FastAPI(
    title="Ак-Жар · диспетчерская API", version="1.1.0",
    responses={422: {"model": ApiError, "description": "Ошибка проверки запроса"}},
)
run_service = RunService()
session_cookie = APIKeyCookie(name=SESSION_COOKIE, auto_error=False)
# Preserve the legacy response declarations in the frozen OpenAPI.
PENDING: dict[int | str, dict[str, Any]] = {
    501: {"model": ApiError, "description": "Операция появится в A1–A5"}
}
AUTH_ERRORS: dict[int | str, dict[str, Any]] = {401: {"model": ApiError}, 403: {"model": ApiError}}
ERRORS: dict[int | str, dict[str, Any]] = {
    404: {"model": ApiError}, 409: {"model": ApiError}, 422: {"model": ApiError}
}


@app.exception_handler(StarletteHTTPException)
async def http_error(_request, exc: StarletteHTTPException) -> JSONResponse:  # type: ignore[no-untyped-def]
    message = str(exc.detail)
    if type(exc) is StarletteHTTPException:
        message = {404: "Маршрут API не найден", 405: "Метод API недоступен"}.get(exc.status_code, message)
    return JSONResponse(
        status_code=exc.status_code,
        content=ApiError(
            code=str(exc.status_code), message=message,
            details={"field_errors": exc.field_errors} if isinstance(exc, RunInputError) else None,
        ).model_dump(),
        headers=exc.headers,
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


@app.exception_handler(SQLAlchemyError)
async def database_error(_request, _exc: SQLAlchemyError) -> JSONResponse:  # type: ignore[no-untyped-def]
    return JSONResponse(
        status_code=503, content=ApiError(code="DATABASE_ERROR", message="База данных недоступна").model_dump(),
    )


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


@app.post("/api/v1/session", responses={401: {"model": ApiError}}, tags=["workspace"])
def log_in(body: Credentials, request: Request, response: Response) -> Identity:
    setting = PASSWORD_SETTINGS.get(body.username)
    expected = getenv(setting) if setting else None
    if not expected or not compare_digest(body.password.encode(), expected.encode()):
        raise HTTPException(401, "Неверный логин или пароль")
    token = token_urlsafe(32)
    now = datetime.now(UTC)
    with SessionLocal() as session:
        session.execute(delete(WorkspaceSessionRecord).where(WorkspaceSessionRecord.expires_at <= now))
        old_token = request.cookies.get(SESSION_COOKIE)
        if old_token:
            session.execute(delete(WorkspaceSessionRecord).where(WorkspaceSessionRecord.token_hash == token_hash(old_token)))
        session.add(WorkspaceSessionRecord(token_hash=token_hash(token), username=body.username,
                                           expires_at=now + timedelta(seconds=SESSION_SECONDS)))
        session.commit()
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, path="/api/v1",
                        httponly=True, samesite="strict",
                        secure=request.url.scheme == "https" or getenv("AKZHAR_SECURE_COOKIE") == "1")
    response.headers["Cache-Control"] = "no-store"
    return identity(body.username)


@app.get("/api/v1/session", responses={401: {"model": ApiError}}, tags=["workspace"])
def current_session(response: Response, token: str | None = Depends(session_cookie)) -> Identity:
    response.headers["Cache-Control"] = "no-store"
    if token:
        with SessionLocal() as session:
            record = session.get(WorkspaceSessionRecord, token_hash(token))
            if record and record.expires_at > datetime.now(UTC) and record.username in PASSWORD_SETTINGS:
                return identity(record.username)
    raise HTTPException(401, "Войдите в рабочее пространство")


@app.delete("/api/v1/session", status_code=204, tags=["workspace"])
def log_out(request: Request) -> Response:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        with SessionLocal() as session:
            session.execute(delete(WorkspaceSessionRecord).where(WorkspaceSessionRecord.token_hash == token_hash(token)))
            session.commit()
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(SESSION_COOKIE, path="/api/v1")
    return response


def require_dispatcher(account: Identity = Depends(current_session)) -> None:
    if account.role != "dispatcher":
        raise HTTPException(403, "Доступно только диспетчеру")


def require_driver(account: Identity = Depends(current_session)) -> Identity:
    if account.role != "driver":
        raise HTTPException(403, "Доступно только водителю")
    return account


dispatcher = APIRouter(dependencies=[Depends(require_dispatcher)], responses=AUTH_ERRORS)


@dispatcher.put("/api/v1/driver-assignments/{vehicle_id}", status_code=204, responses=ERRORS, tags=["workspace"])
def assign_driver(vehicle_id: str, body: AssignmentRequest) -> None:
    username = next((name for name, bus in DRIVER_BUSES.items() if bus == vehicle_id), None)
    if username is None:
        raise HTTPException(409, "Для автобуса нет учебной учётной записи водителя")
    with SessionLocal() as session:
        snapshot = run_service.snapshot(body.run_id, session)
        if not any(vehicle.vehicle_id == vehicle_id for vehicle in snapshot.vehicles):
            raise HTTPException(409, "Автобуса нет в этом прогоне")
        insert_once(session, DriverAssignmentRecord, username=username, run_id=body.run_id)
        session.execute(update(DriverAssignmentRecord).where(
            DriverAssignmentRecord.username == username,
        ).values(run_id=body.run_id))
        session.commit()


@app.get("/api/v1/driver/snapshot", responses=AUTH_ERRORS, tags=["workspace"])
def driver_snapshot(account: Identity = Depends(require_driver)) -> DriverView:
    bus = DRIVER_BUSES[account.username]
    with SessionLocal() as session:
        assignment = session.get(DriverAssignmentRecord, account.username)
        if assignment is None:
            return DriverView(vehicle_id=bus)
        snapshot = run_service.snapshot(assignment.run_id, session)
    vehicle = next((item for item in snapshot.vehicles if item.vehicle_id == bus), None)
    route_id = (vehicle.route_id if vehicle else None) or snapshot.route_id
    return DriverView(vehicle_id=bus, run_id=snapshot.run_id, status=snapshot.status, route_id=route_id,
                      vehicle=vehicle, peers=[
                          PeerPosition(vehicle_id=item.vehicle_id, position=item.position,
                                       position_quality=item.position_quality)
                          for item in snapshot.vehicles if item.vehicle_id != bus and item.position is not None
                          and (item.route_id or snapshot.route_id) == route_id
                      ], commands=[item for item in snapshot.driver_commands if item.vehicle_id == bus])


@app.get("/api/v1/scenarios", response_model=ScenarioCatalog, responses=PENDING, tags=["scenarios"])
def scenarios() -> ScenarioCatalog:
    with SessionLocal() as session:
        return read_scenarios(session)


@dispatcher.get("/api/v1/runs", responses=ERRORS, tags=["runs"])
def list_runs(scenario_id: str | None = None, status: RunStatus | None = None,
              run_mode: Literal["manual", "automatic"] | None = None,
              after: str | None = None, limit: int = Query(default=20, ge=1, le=100)) -> RunPage:
    with SessionLocal() as session:
        return page(session, scenario_id=scenario_id, status=status, run_mode=run_mode, after=after, limit=limit)


@dispatcher.get("/api/v1/runs/{run_id}", response_model=Run, responses=ERRORS, tags=["runs"])
def read_run(run_id: str) -> Run:
    with SessionLocal() as session:
        record = require_run(session, run_id)
        config = record.parameters["config"]
        return Run.model_validate(record, from_attributes=True).model_copy(update={
            "overrides": record.parameters["overrides"],
            "observation_mode": config.get("observation_mode", "door"),
            "fare_miss_rate": config.get("fare_miss_rate", 0),
        })


@dispatcher.get("/api/v1/runs/{run_id}/demand-estimates", responses=ERRORS, tags=["runs"])
def demand_estimates(run_id: str) -> list[DemandEstimate]:
    with SessionLocal() as session:
        return [DemandEstimate.model_validate(item)
                for item in require_run(session, run_id).demand_estimates or []]


@dispatcher.post("/api/v1/runs", response_model=Run, status_code=201, responses={**PENDING, **ERRORS}, tags=["runs"])
def create_run(body: RunCreate) -> Run:
    with SessionLocal() as session:
        return run_service.create(body, session)


@dispatcher.post("/api/v1/experiment-groups", status_code=202, responses=ERRORS, tags=["experiments"])
def start_experiment(body: ExperimentCreate, tasks: BackgroundTasks,
                     key: str = Header(alias="Idempotency-Key")) -> ExperimentGroup:
    with SessionLocal() as session:
        group = create_group(session, run_service, key, body)
    if group.status in ("created", "running"):
        tasks.add_task(execute_group, SessionLocal, run_service, group.id)
    return group


@dispatcher.get("/api/v1/experiment-groups/{group_id}", responses=ERRORS, tags=["experiments"])
def read_experiment(group_id: str) -> ExperimentGroup:
    with SessionLocal() as session:
        return describe(session, group_id)


@dispatcher.post("/api/v1/experiment-groups/{group_id}/resume", status_code=202, responses=ERRORS, tags=["experiments"])
def resume_experiment(group_id: str, tasks: BackgroundTasks) -> ExperimentGroup:
    with SessionLocal() as session:
        group = describe(session, group_id)
    if group.status in ("created", "running"):
        tasks.add_task(execute_group, SessionLocal, run_service, group_id)
    return group


@dispatcher.post("/api/v1/runs/{run_id}/advance", response_model=Snapshot, responses={**PENDING, **ERRORS}, tags=["runs"])
def advance(run_id: str, body: AdvanceRequest) -> Snapshot:
    with SessionLocal() as session:
        return run_service.advance(run_id, body.simulation_seconds, session)


@dispatcher.post("/api/v1/runs/{run_id}/control", response_model=Run, responses={**PENDING, **ERRORS}, tags=["runs"])
def control(run_id: str, body: ControlRequest) -> Run:
    with SessionLocal() as session:
        return run_service.control(run_id, body, session)


@dispatcher.get("/api/v1/runs/{run_id}/snapshot", response_model=Snapshot, responses={**PENDING, **ERRORS}, tags=["runs"])
def snapshot(run_id: str) -> Snapshot:
    with SessionLocal() as session:
        return run_service.snapshot(run_id, session)


@dispatcher.get(
    "/api/v1/runs/{run_id}/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}, "description": "SSE: id=sequence, event=run_event, data=RunEvent JSON. Last-Event-ID resumes after the given sequence."}, **PENDING, **ERRORS},
    tags=["runs"],
)
def stream(run_id: str, last_event_id: int | None = Header(default=None, alias="Last-Event-ID")) -> StreamingResponse:
    cursor = last_event_id if last_event_id is not None else 0
    if not 0 <= cursor < 2**63:
        raise HTTPException(422, "Last-Event-ID должен быть неотрицательным 64-битным целым числом")
    with SessionLocal() as session:
        require_run(session, run_id)

    def read_page(after: int) -> tuple[EventPage, bool]:
        with SessionLocal() as session:
            terminal = require_run(session, run_id).status in TERMINAL
            return run_service.events(run_id, after, 100, session), terminal

    async def event_stream() -> AsyncIterator[str]:
        nonlocal cursor
        idle = 0
        while True:
            page, terminal = await run_in_threadpool(read_page, cursor)
            for event in page.items:
                cursor = event.sequence
                yield f"id: {cursor}\nevent: run_event\ndata: {event.model_dump_json()}\n\n"
            if page.next_after is not None:
                continue
            if terminal:
                break
            idle = 0 if page.items else idle + 1
            if idle >= 15:
                yield ": keep-alive\n\n"
                idle = 0
            await sleep(1)

    return StreamingResponse(
        event_stream(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@dispatcher.get("/api/v1/runs/{run_id}/recommendations", response_model=RecommendationList, responses={**PENDING, **ERRORS}, tags=["recommendations"])
def recommendations(run_id: str) -> RecommendationList:
    with SessionLocal() as session:
        return run_service.recommendations(run_id, session)


@dispatcher.post("/api/v1/runs/{run_id}/decisions", response_model=Decision, status_code=201, responses={**PENDING, **ERRORS}, tags=["decisions"])
def decision(run_id: str, body: DecisionCreate, idempotency_key: str = Header(alias="Idempotency-Key")) -> Decision:
    with SessionLocal() as session:
        return run_service.decide(run_id, idempotency_key, body, session)


@dispatcher.post("/api/v1/runs/{run_id}/driver-commands", response_model=Decision, status_code=201,
          responses=ERRORS, tags=["decisions"])
def send_driver_command(run_id: str, body: DriverCommandCreate) -> Decision:
    with SessionLocal() as session:
        return run_service.send_command(run_id, body, session)


@app.put("/api/v1/runs/{run_id}/driver-commands/{decision_id}/receipt/{vehicle_id}", response_model=DriverCommand,
         responses={**ERRORS, **AUTH_ERRORS}, tags=["decisions"])
def acknowledge_driver_command(run_id: str, decision_id: str, vehicle_id: str,
                               account: Identity = Depends(require_driver)) -> DriverCommand:
    if vehicle_id != DRIVER_BUSES[account.username]:
        raise HTTPException(403, "Команда недоступна для вашего назначения")
    with SessionLocal() as session:
        # Take the assignment lock before the run lock so a concurrent reassignment
        # cannot grant a receipt to a driver who has already moved to another run.
        session.execute(update(DriverAssignmentRecord).where(
            DriverAssignmentRecord.username == account.username,
        ).values(run_id=DriverAssignmentRecord.run_id))
        assignment = session.get(DriverAssignmentRecord, account.username)
        if assignment is None or assignment.run_id != run_id:
            raise HTTPException(403, "Команда недоступна для вашего назначения")
        return run_service.acknowledge(run_id, decision_id, vehicle_id, session)


@dispatcher.get("/api/v1/runs/{run_id}/events", response_model=EventPage, responses={**PENDING, **ERRORS}, tags=["runs"])
def events(run_id: str, after: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=500)) -> EventPage:
    if after >= 2**63:
        raise HTTPException(422, "Курсор журнала превышает допустимый диапазон")
    with SessionLocal() as session:
        return run_service.events(run_id, after, limit, session)


def export_response(filename: str) -> dict[str, Any]:
    return {"headers": {"Content-Disposition": {
        "description": f'Имя JSON-файла для скачивания: attachment; filename="{filename}"',
        "schema": {"type": "string"},
        "required": True,
    }}}


@dispatcher.get(
    "/api/v1/experiment-groups/{group_id}/export", tags=["experiments"],
    responses={**ERRORS, 200: export_response("comparison-{id}.json")},
)
def export_experiment(group_id: str, response: Response) -> Comparison:
    with SessionLocal() as session:
        result = describe(session, group_id).comparison
    if result is None:
        raise HTTPException(409, "Сравнение доступно после завершения эксперимента")
    response.headers["Content-Disposition"] = f'attachment; filename="comparison-{result.id}.json"'
    return result


@dispatcher.get(
    "/api/v1/runs/{run_id}/metrics", response_model=RunMetrics, tags=["runs"],
    responses={**PENDING, **ERRORS, 200: export_response("run-{run_id}.json")},
)
def metrics(run_id: str, response: Response) -> RunMetrics:
    with SessionLocal() as session:
        result = run_service.metrics(run_id, session)
    response.headers["Content-Disposition"] = f'attachment; filename="run-{result.run_id}.json"'
    return result


@dispatcher.post(
    "/api/v1/comparisons", response_model=Comparison, status_code=201, tags=["comparisons"],
    responses={**PENDING, **ERRORS, 201: export_response("comparison-{id}.json")},
)
def comparison(body: ComparisonCreate, response: Response) -> Comparison:
    with SessionLocal() as session:
        result = run_service.comparison(body, session)
    response.headers["Content-Disposition"] = f'attachment; filename="comparison-{result.id}.json"'
    return result


app.include_router(dispatcher)
