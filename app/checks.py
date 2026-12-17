"""One check of the store from start to finish: look, decide, draft. Also the owner's questions about it.

The agent does the deciding. Whatever it leaves open, or everything when it is not available, falls to the built-in
rules, so a check always finishes. Only one job runs at a time.
"""

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta

from . import agent, approvals, config, db, planner, rules, simulator
from .config import SNOOZE_DAYS
from .planner import Assessment
from .rules import Decision
from .toolbox import Step, Toolbox

log = logging.getLogger("planner.checks")


class Busy(Exception):
    """Another job is still running."""


@dataclass
class Progress:
    """What the dashboard shows while a job runs."""

    running: bool = False
    stage: str = ""
    steps: list[dict] = field(default_factory=list)  # what the agent did so far
    error: str | None = None


progress = Progress()
_one_at_a_time = threading.Lock()


# --- Jobs a person or the daily timer can start ---------------------------------------------------


def start(job: Callable[[], None]) -> None:
    """Run a job in the background. The dashboard follows along through `progress`."""
    if not _one_at_a_time.acquire(blocking=False):
        raise Busy
    progress.__dict__.update(vars(Progress(running=True, stage="Starting")))

    def work():
        error = None
        try:
            job()
        except Exception:
            log.exception("The job failed")
            error = "Something went wrong, so this stopped early. Please try again."
        finally:
            progress.stage, progress.error, progress.running = "", error, False
            _one_at_a_time.release()

    threading.Thread(target=work, daemon=True).start()


def check() -> None:
    """Check every product and draft whatever needs approval."""
    with db.writing() as conn:
        approvals.end_finished_price_matches(conn)
    with db.reading() as conn:
        progress.stage = "Reading stock, sales and competitor prices"
        waiting_before = _pending(conn)
        view = planner.assess(conn)
        toolbox = Toolbox(
            view,
            _notes(conn),
            db.spent_today(conn),
            settled=_settled(conn, view.today, SNOOZE_DAYS, include_rejected=True),
        )

    result, note = _let_agent_decide(toolbox, [], agent.MORNING)
    by_agent = {d.product_id: d for d in toolbox.decisions.values()}
    by_rules = rules.decide_all([a for a in view.assessments if a.product_id not in by_agent], toolbox.left_to_spend())
    decided = by_agent | {d.product_id: d for d in by_rules}
    decisions = [decided[a.product_id] for a in view.assessments]
    if by_agent and (left := toolbox.undecided()):
        note = f"{note or 'the agent left them open'}, so the built-in rules decided on {len(left)} of the products"

    progress.stage = "Saving the suggestions"
    with db.writing() as conn:
        flagged = sum(a.flagged for a in view.assessments)
        check_id = conn.execute(
            """INSERT INTO checks (day, finished_at, products_checked, products_flagged, decided_by, model,
                                   conversation, note, summary, accuracy) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                view.today.isoformat(),
                datetime.now(UTC).isoformat(timespec="seconds"),
                len(view.assessments),
                flagged,
                "agent" if by_agent else "rules",
                result.model if result else None,
                json.dumps(result.conversation) if result else None,
                note,
                toolbox.summary or rules.summarize(view.assessments, decisions),
                json.dumps({"model": view.accuracy.typical_error, "naive": view.accuracy.naive_error}),
            ),
        ).lastrowid
        # Anything a person decided on while this check was running is settled, so leave those products alone.
        handled = {product_id for key, product_id in waiting_before.items() if key not in _pending(conn)}
        conn.execute("DELETE FROM purchase_orders WHERE status = 'pending'")
        conn.execute("DELETE FROM price_changes WHERE status = 'pending'")
        for a, decision in zip(view.assessments, decisions, strict=True):
            _save(conn, check_id, view.today, a, decision, draft=a.product_id not in handled)
        _save_steps(conn, check_id, toolbox)
        conn.execute(
            """DELETE FROM decisions WHERE check_id < ?
               AND id NOT IN (SELECT decision_id FROM purchase_orders WHERE decision_id IS NOT NULL)
               AND id NOT IN (SELECT decision_id FROM price_changes WHERE decision_id IS NOT NULL)""",
            (check_id,),
        )


def ask(text: str, product_id: int | None) -> None:
    """The owner says something to the agent. It answers, and may change its suggestions."""
    with db.reading() as conn:
        last = conn.execute("SELECT * FROM checks ORDER BY id DESC LIMIT 1").fetchone()
        view = planner.assess(conn)
        orders = conn.execute(
            """SELECT p.sku, p.name, o.quantity, o.quantity * o.unit_cost_cents AS cents FROM purchase_orders o
               JOIN products p ON p.id = o.product_id WHERE o.status = 'pending'"""
        ).fetchall()
        settled = _settled(conn, view.today, 0, include_rejected=False)
        decided = _settled(conn, view.today, SNOOZE_DAYS, include_rejected=True)
        spent = db.spent_today(conn)
        toolbox = Toolbox(view, _notes(conn), spent, settled, {o["sku"]: o["cents"] for o in orders})
    conversation = json.loads(last["conversation"] or "[]")
    about = next((a for a in view.assessments if a.product_id == product_id), None)
    _watch(Step("owner", text, product_id=product_id))

    request = f"The owner writes about {about.name} ({about.sku}): {text}" if about else f"The owner writes: {text}"
    # Facts it needs to answer truthfully, because things may have changed since it last looked.
    suggested = ", ".join(f"{o['quantity']} × {o['name']} for {rules.money(o['cents'])}" for o in orders) or "none"
    # Every sum is spelled out, because a small model subtracts the waiting orders a second time.
    waiting = sum(o["cents"] for o in orders)
    request += f"\n\n(Where things stand: today's limit is {rules.money(config.BUYING_LIMIT_CENTS)}."
    request += f" Orders approved today: {rules.money(spent)}."
    request += f" Orders waiting for the owner: {suggested}, {rules.money(waiting)} in total."
    request += f" Once all of these are approved, {rules.money(toolbox.left_to_spend())} of the limit is still left."
    request += "".join(f" {toolbox.products[sku].name}: {why}." for sku, why in decided.items())
    request += " Do not bring up again what was turned down, unless the owner asks about it.)"
    toolbox.background = " ".join([m["content"] for m in conversation if m["role"] == "tool"] + [request])
    result, problem = _let_agent_decide(toolbox, conversation, request)
    reply = (
        result.reply if result and result.reply else f"I could not answer, because {problem or 'nothing came back'}."
    )
    _watch(Step("agent", reply, product_id=product_id))

    with db.writing() as conn:
        if result:
            conn.execute(
                "UPDATE checks SET conversation = ? WHERE id = ?", (json.dumps(result.conversation), last["id"])
            )
        for sku, decision in toolbox.decisions.items():
            a = toolbox.products[sku]
            conn.execute("DELETE FROM purchase_orders WHERE status = 'pending' AND product_id = ?", (a.product_id,))
            conn.execute("DELETE FROM price_changes WHERE status = 'pending' AND product_id = ?", (a.product_id,))
            _save(conn, last["id"], view.today, a, decision, draft=True)
        _save_steps(conn, last["id"], toolbox)


def next_day() -> None:
    """The daily routine: a day of trading goes by, then the morning check."""
    progress.stage = "Trading for a day"
    with db.writing() as conn:
        simulator.next_day(conn)
    check()


def open_fresh_store() -> None:
    """Start the demo over. The count of agent runs carries over, so a reset cannot lift the daily limit."""
    progress.stage = "Setting up the demo store"
    runs = None
    if db.is_ready():
        with db.reading() as conn:
            runs = db.get_meta(conn, "agent_runs")

    def fill(conn):
        simulator.open_store(conn, datetime.now(UTC).date())
        if runs:
            db.set_meta(conn, "agent_runs", runs)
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


def _let_agent_decide(toolbox: Toolbox, conversation: list, request: str) -> tuple[agent.Result | None, str | None]:
    """Run the agent. Returns what it did, and what went wrong if something did."""
    if not agent.is_connected():
        return None, "no AI service is connected"
    progress.stage = "The agent is at work"
    try:
        _count_run()
        result = agent.run(conversation, request, toolbox, _watch)
        return result, result.stopped_early
    except agent.Unavailable as reason:
        log.warning("The agent stopped: %s", reason)
        return None, str(reason)


def _watch(step: Step) -> None:
    progress.steps.append(asdict(step))


def _count_run() -> None:
    """Anyone with the link can press the button, so cap the runs per day."""
    today = datetime.now(UTC).date().isoformat()
    with db.writing() as conn:
        day, _, count = (db.get_meta(conn, "agent_runs") or "").partition("|")
        used = int(count) if day == today else 0
        if used >= config.AGENT_RUNS_PER_DAY:
            raise agent.Unavailable(f"today's limit of {config.AGENT_RUNS_PER_DAY} agent runs was reached")
        db.set_meta(conn, "agent_runs", f"{today}|{used + 1}")


def _notes(conn) -> list[dict]:
    """What the agent remembers, newest last."""
    rows = conn.execute(
        """SELECT n.day, n.source, n.text, p.sku FROM notes n LEFT JOIN products p ON p.id = n.product_id
           ORDER BY n.id DESC LIMIT 30"""
    ).fetchall()
    return [{**dict(row), "day": rules.day(row["day"])} for row in reversed(rows)]


def _settled(conn, today: date, days: int, include_rejected: bool) -> dict[str, str]:
    """Products the owner already decided on, which the agent must not bring up again."""
    statuses = ("approved", "received", "ended") + (("rejected",) if include_rejected else ())
    since = (today - timedelta(days=days)).isoformat()
    result = {}
    for what, table in (("an order", "purchase_orders"), ("a new price", "price_changes")):
        for row in conn.execute(
            f"""SELECT p.sku, t.status, t.decided_day FROM {table} t JOIN products p ON p.id = t.product_id
                WHERE t.decision_id IS NOT NULL AND t.decided_day IS NOT NULL"""
        ):
            rejected = row["status"] == "rejected"
            recent = row["decided_day"] > since if rejected else row["decided_day"] == today.isoformat()
            if row["status"] in statuses and recent:
                verdict = "turned down" if rejected else "approved"
                result[row["sku"]] = f"the owner {verdict} {what} on {rules.day(row['decided_day'])}"
    return result


def _save(conn, check_id: int, today: date, a: Assessment, decision: Decision, draft: bool) -> None:
    conn.execute("DELETE FROM decisions WHERE check_id = ? AND product_id = ?", (check_id, a.product_id))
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
            (decision_id, a.product_id, match.competitor, a.price_cents, match.price_cents, today.isoformat()),
        )


def _save_steps(conn, check_id: int, toolbox: Toolbox) -> None:
    conn.executemany(
        "INSERT INTO steps (check_id, kind, tool, product_id, title, detail) VALUES (?, ?, ?, ?, ?, ?)",
        [(check_id, s["kind"], s["tool"], s["product_id"], s["title"], s["detail"]) for s in progress.steps],
    )
    for note in toolbox.new_notes:
        a = toolbox.products.get((note.sku or "").strip().upper())
        db.add_note(conn, "agent", note.text.strip(), a.product_id if a else None)


def _pending(conn) -> dict[tuple[str, int], int]:
    """Open suggestions as {(kind, id): product_id}."""
    return {
        (table, row["id"]): row["product_id"]
        for table in ("purchase_orders", "price_changes")
        for row in conn.execute(f"SELECT id, product_id FROM {table} WHERE status = 'pending'")
    }
