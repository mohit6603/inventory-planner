"""The web app: a small JSON API and the dashboard that uses it."""

import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import approvals, checks, config, db, snapshots, views

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("azure").setLevel(logging.WARNING)
log = logging.getLogger("planner")

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not config.DB_PATH.exists():
        snapshots.restore()
    if not db.is_ready():
        checks.start(checks.open_fresh_store)
    if config.DAILY_CHECK:
        threading.Thread(target=_daily_timer, daemon=True).start()
    yield


def _daily_timer() -> None:
    """Start the daily check once per day. When the host puts the app to sleep, this catches up on waking."""
    while True:
        try:
            if db.is_ready() and checks.daily_check_is_due():
                checks.start(checks.daily)
        except checks.Busy:
            pass
        except Exception:
            log.exception("The daily timer hit a problem and will try again")
        time.sleep(60)


app = FastAPI(title="Inventory Planner", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/docs"):
        return response  # FastAPI's own docs page loads its scripts from elsewhere
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )
    response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else "no-cache"
    return response


# --- Looking --------------------------------------------------------------------------------------


@app.get("/api/progress")
def get_progress(after: int = 0) -> dict:
    """What is running, and the agent's steps after the ones the dashboard already has."""
    now = checks.progress
    return {"running": now.running, "stage": now.stage, "error": now.error, "steps": now.steps[max(after, 0) :]}


@app.get("/api/dashboard")
def get_dashboard() -> dict:
    if not db.is_ready():  # the store is being set up for the first time
        return {"check": None, "progress": get_progress()}
    with db.reading() as conn:
        return views.dashboard(conn)


@app.get("/api/products")
def get_products() -> list[dict]:
    with db.reading() as conn:
        return views.products(conn)


@app.get("/api/products/{product_id}")
def get_product(product_id: int) -> dict:
    with db.reading() as conn:
        product = views.product(conn, product_id)
    if product is None:
        raise HTTPException(404, "There is no such product.")
    return product


@app.get("/api/agent")
def get_agent() -> dict:
    with db.reading() as conn:
        return views.agent_log(conn)


@app.get("/api/history")
def get_history() -> dict:
    with db.reading() as conn:
        return views.history(conn)


# --- Deciding -------------------------------------------------------------------------------------


class Reason(BaseModel):
    reason: str = Field("", max_length=300)


@app.post("/api/orders/{order_id}/{verdict}", status_code=204)
def decide_order(order_id: int, verdict: str, why: Reason | None = None) -> None:
    _decide(approvals.decide_order, order_id, verdict, why)


@app.post("/api/price-changes/{change_id}/{verdict}", status_code=204)
def decide_price(change_id: int, verdict: str, why: Reason | None = None) -> None:
    _decide(approvals.decide_price, change_id, verdict, why)


def _decide(action, row_id: int, verdict: str, why: Reason | None) -> None:
    if verdict not in ("approve", "reject"):
        raise HTTPException(404, "Choose approve or reject.")
    try:
        with db.writing() as conn:
            action(conn, row_id, verdict == "approve", why.reason if why else "")
    except KeyError:
        raise HTTPException(404, "A newer check has replaced this suggestion.") from None
    except approvals.AlreadyHandled as handled:
        raise HTTPException(409, f"This was already {handled}.") from None


# --- Talking to the agent -------------------------------------------------------------------------


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    product_id: int | None = None


@app.post("/api/agent/messages", status_code=202)
def talk_to_agent(message: Message) -> None:
    with db.reading() as conn:
        check = conn.execute("SELECT conversation FROM checks ORDER BY id DESC LIMIT 1").fetchone()
    if not check or not check["conversation"]:
        raise HTTPException(409, "The agent did not do this check, so it has nothing to say about it.")
    _start(lambda: checks.ask(message.text.strip(), message.product_id))


@app.delete("/api/notes/{note_id}", status_code=204)
def forget(note_id: int) -> None:
    with db.writing() as conn:
        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))


# --- Running --------------------------------------------------------------------------------------


@app.post("/api/check", status_code=202)
def run_check() -> None:
    _start(checks.check)


@app.post("/api/next-day", status_code=202)
def run_next_day() -> None:
    _start(checks.next_day)


@app.post("/api/start-over", status_code=202)
def start_over() -> None:
    _start(checks.open_fresh_store)


def _start(job) -> None:
    try:
        checks.start(job)
    except checks.Busy:
        raise HTTPException(409, "A check is already running.") from None


# --- Pages ----------------------------------------------------------------------------------------


@app.get("/healthz", include_in_schema=False)
def health() -> dict:
    return {"ok": True}


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
