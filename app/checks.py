"""One check of the store from start to finish: look, forecast, decide, draft. Only one runs at a time."""

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime

from . import approvals, claude, db, planner, rules, simulator
from .config import CLAUDE_CHECKS_PER_DAY
from .planner import Assessment
from .rules import Decision

log = logging.getLogger("planner.checks")


class Busy(Exception):
    """Another check is still running."""


@dataclass
class Progress:
    """What the dashboard shows while a check runs."""

    running: bool = False
    stage: str = ""
    done: int = 0
    total: int = 0
    error: str | None = None


progress = Progress()
_one_at_a_time = threading.Lock()


# --- Jobs a person or the daily timer can start ---------------------------------------------------


def start(job: Callable[[], None]) -> None:
    """Run a job in the background. The dashboard follows along through `progress`."""
    if not _one_at_a_time.acquire(blocking=False):
        raise Busy
    _report("Starting", running=True)

    def work():
        try:
            job()
            _report("", running=False)
        except Exception:
            log.exception("The check failed")
            _report("", running=False, error="The check stopped because of an unexpected error. Please try again.")
        finally:
            _one_at_a_time.release()

    threading.Thread(target=work, daemon=True).start()


def check() -> None:
    """Check every product and draft whatever needs approval."""
    with db.writing() as conn:
        approvals.end_finished_price_matches(conn)
    with db.reading() as conn:
        count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        _report(f"Checking stock and competitor prices, and forecasting sales for {count} products")
        waiting_before = _pending(conn)
        view = planner.assess(conn)

    flagged = [a for a in view.assessments if a.flagged]
    decisions, summary, model, note = _decide(flagged, view.today)
    decided = {d.product_id: d for d in decisions}
    decisions = [decided.get(a.product_id) or rules.decide(a) for a in view.assessments]

    _report("Drafting orders")
    with db.writing() as conn:
        check_id = conn.execute(
            """INSERT INTO checks (day, finished_at, products_checked, products_flagged, decided_by, model, note,
                                   summary, accuracy) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                view.today.isoformat(),
                datetime.now(UTC).isoformat(timespec="seconds"),
                len(view.assessments),
                len(flagged),
                "claude" if model else "rules",
                model,
                note,
                summary,
                json.dumps({"model": view.accuracy.typical_error, "naive": view.accuracy.naive_error}),
            ),
        ).lastrowid
        # Anything a person decided on while this check was running is settled, so leave those products alone.
        settled = {product_id for key, product_id in waiting_before.items() if key not in _pending(conn)}
        conn.execute("DELETE FROM purchase_orders WHERE status = 'pending'")
        conn.execute("DELETE FROM price_changes WHERE status = 'pending'")
        for a, decision in zip(view.assessments, decisions, strict=True):
            _save(conn, check_id, view.today, a, decision, draft=a.product_id not in settled)
        conn.execute(
            """DELETE FROM decisions WHERE check_id < ?
               AND id NOT IN (SELECT decision_id FROM purchase_orders WHERE decision_id IS NOT NULL)
               AND id NOT IN (SELECT decision_id FROM price_changes WHERE decision_id IS NOT NULL)""",
            (check_id,),
        )


def next_day() -> None:
    """The daily routine: a day of trading goes by, then the morning check."""
    _report("Trading for a day")
    with db.writing() as conn:
        simulator.next_day(conn)
    check()


def open_fresh_store() -> None:
    """Start the demo over. The count of Claude calls carries over, so a reset cannot lift the spending guard."""
    _report("Setting up the demo store")
    calls = None
    if db.is_ready():
        with db.reading() as conn:
            calls = db.get_meta(conn, "claude_calls")

    def fill(conn):
        simulator.open_store(conn, datetime.now(UTC).date())
        if calls:
            db.set_meta(conn, "claude_calls", calls)
        db.set_meta(conn, "last_daily_check", datetime.now(UTC).date().isoformat())

    db.create(fill)
    check()


def daily_check_is_due() -> bool:
    with db.reading() as conn:
        return db.get_meta(conn, "last_daily_check") != datetime.now(UTC).date().isoformat()


def daily() -> None:
    """Runs once per real day. If the app was asleep it runs on waking up, and only once, however long it slept."""
    with db.writing() as conn:
        db.set_meta(conn, "last_daily_check", datetime.now(UTC).date().isoformat())
    next_day()


# --- Steps ----------------------------------------------------------------------------------------


def _decide(flagged: list[Assessment], today: date) -> tuple[list[Decision], str, str | None, str | None]:
    """Ask Claude, or fall back to the rules. Returns decisions, summary, model name and why Claude was not used."""
    note = None
    if not claude.is_connected():
        note = "no Claude API key is set"
    elif flagged:
        _report(f"Asking Claude about the {len(flagged)} products that need attention", total=len(flagged))
        try:
            _count_claude_call()
            return *claude.decide(flagged, today, lambda done: _report(progress.stage, done, len(flagged))), None
        except claude.Unavailable as reason:
            log.warning("Using the built-in rules: %s", reason)
            note = str(reason)
    decisions = [rules.decide(a) for a in flagged]
    return decisions, rules.summarize(flagged, decisions), None, note


def _count_claude_call() -> None:
    """Spending guard: anyone with the link can press the button, so cap the calls per day."""
    today = datetime.now(UTC).date().isoformat()
    with db.writing() as conn:
        day, _, count = (db.get_meta(conn, "claude_calls") or "").partition("|")
        used = int(count) if day == today else 0
        if used >= CLAUDE_CHECKS_PER_DAY:
            raise claude.Unavailable(f"today's limit of {CLAUDE_CHECKS_PER_DAY} Claude checks was reached")
        db.set_meta(conn, "claude_calls", f"{today}|{used + 1}")


def _save(conn, check_id: int, today: date, a: Assessment, decision: Decision, draft: bool) -> None:
    decision_id = conn.execute(
        """INSERT INTO decisions (check_id, product_id, action, headline, explanation, caution, decided_by,
                                  rules_action, flagged, facts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            check_id,
            a.product_id,
            decision.action,
            decision.headline,
            decision.explanation,
            decision.caution,
            decision.decided_by,
            rules.choose(a),
            a.flagged,
            json.dumps(a.facts()),
        ),
    ).lastrowid
    if not draft:
        return
    if decision.action == "reorder":
        conn.execute(
            """INSERT INTO purchase_orders (decision_id, product_id, supplier_id, quantity, unit_cost_cents, status,
                                            created_day) VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
            (decision_id, a.product_id, a.supplier_id, a.order.quantity, a.cost_cents, today.isoformat()),
        )
    elif decision.action == "lower_price":
        match = a.price_match
        conn.execute(
            """INSERT INTO price_changes (decision_id, product_id, competitor, old_price_cents, new_price_cents,
                                          status, created_day) VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
            (
                decision_id,
                a.product_id,
                match.competitor,
                a.price_cents,
                match.price_cents,
                today.isoformat(),
            ),
        )


def _pending(conn) -> dict[tuple[str, int], int]:
    """Open suggestions as {(kind, id): product_id}."""
    return {
        (table, row["id"]): row["product_id"]
        for table in ("purchase_orders", "price_changes")
        for row in conn.execute(f"SELECT id, product_id FROM {table} WHERE status = 'pending'")
    }


def _report(stage: str, done: int = 0, total: int = 0, *, running: bool = True, error: str | None = None) -> None:
    progress.__dict__.update(asdict(Progress(running, stage, done, total, error)))
