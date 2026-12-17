"""Read-only views of the store, shaped for the dashboard."""

import json
import sqlite3
from datetime import timedelta

from . import agent, db
from .checks import progress
from .config import BUYING_LIMIT_CENTS

CHART_DAYS = 56  # eight weeks of history fit a chart comfortably
OPEN_ORDER = "SELECT SUM(quantity) FROM purchase_orders WHERE product_id = p.id AND status = 'approved'"


def dashboard(conn: sqlite3.Connection) -> dict:
    today = db.today(conn)
    check = conn.execute("SELECT * FROM checks ORDER BY id DESC LIMIT 1").fetchone()
    result = {
        "today": today.isoformat(),
        "progress": {"running": progress.running, "stage": progress.stage},
        "agent_connected": agent.is_connected(),
        "check": None,
    }
    if check is None:  # the very first check is still running
        return result

    orders = [order_form(conn, row) for row in _rows(conn, "purchase_orders", "o.status = 'pending'")]
    prices = [price_tag(conn, row) for row in _rows(conn, "price_changes", "o.status = 'pending'")]
    held = conn.execute(
        """SELECT d.*, p.name, p.sku FROM decisions d JOIN products p ON p.id = d.product_id
           WHERE check_id = ? AND action = 'do_nothing' AND flagged ORDER BY p.name""",
        (check["id"],),
    ).fetchall()
    facts = {
        row["product_id"]: json.loads(row["facts"])
        for row in conn.execute("SELECT product_id, facts FROM decisions WHERE check_id = ?", (check["id"],))
    }
    week_ahead = (today + timedelta(days=7)).isoformat()
    planned = sum(order["total_cents"] for order in orders)
    result |= {
        "check": {
            key: check[key] for key in ("id", "day", "products_checked", "decided_by", "model", "note", "summary")
        }
        | {
            "accuracy": json.loads(check["accuracy"]),
            "steps": conn.execute("SELECT COUNT(*) FROM steps WHERE check_id = ?", (check["id"],)).fetchone()[0],
            "can_talk": check["conversation"] is not None,
        },
        "limit": {"total_cents": BUYING_LIMIT_CENTS, "left_cents": BUYING_LIMIT_CENTS - db.spent_today(conn) - planned},
        "orders": sorted(orders, key=lambda o: -o["worth_cents"]),
        "price_changes": sorted(prices, key=lambda p: -p["worth_cents"]),
        "held": [{key: row[key] for key in ("product_id", "name", "sku", "headline")} for row in held],
        "numbers": {
            "products": len(facts),
            "runs_out_within_a_week": sum((f["runs_out_on"] or "9999") <= week_ahead for f in facts.values()),
            "undercut": sum(f["undercut"] is not None for f in facts.values()),
        },
        "overnight": overnight(conn),
    }
    return result


def overnight(conn: sqlite3.Connection) -> list[dict]:
    """What the world did since yesterday morning, without the owner's own clicks."""
    today = db.today(conn)
    rows = conn.execute(
        """SELECT kind, text, product_id FROM events
           WHERE (day = ? AND kind IN ('sales', 'sold_out'))
              OR (day = ? AND kind IN ('delivery', 'price_cut', 'price_restored'))
           ORDER BY id""",
        ((today - timedelta(days=1)).isoformat(), today.isoformat()),
    )
    return [dict(row) for row in rows]


def products(conn: sqlite3.Connection) -> list[dict]:
    """The full catalog with live stock and prices, plus what the latest check concluded."""
    rows = conn.execute(
        f"""SELECT p.id, p.sku, p.name, p.category, p.stock, p.price_cents, ({OPEN_ORDER}) AS on_order,
                   d.action, d.headline, d.flagged, d.facts,
                   EXISTS (SELECT 1 FROM purchase_orders o WHERE o.decision_id = d.id AND o.status = 'pending')
                   OR EXISTS (SELECT 1 FROM price_changes c WHERE c.decision_id = d.id AND c.status = 'pending')
                   AS waiting
            FROM products p
            JOIN decisions d ON d.product_id = p.id AND d.check_id = (SELECT MAX(id) FROM checks)
            ORDER BY p.id"""
    )
    result = []
    for row in rows:
        facts = json.loads(row["facts"])
        rival, price = min(facts["competitors"].items(), key=lambda item: item[1], default=(None, None))
        result.append(
            {key: row[key] for key in ("id", "sku", "name", "category", "stock", "price_cents", "action", "headline")}
            | {
                "on_order": row["on_order"] or 0,
                "waiting": bool(row["waiting"]),
                "flagged": bool(row["flagged"]),
                "next_14_days": facts["next_14_days"],
                "runs_out_on": facts["runs_out_on"],
                "cheapest": {"name": rival, "price_cents": price} if rival else None,
            }
        )
    return result


def product(conn: sqlite3.Connection, product_id: int) -> dict | None:
    """One product in depth: the latest decision, the numbers behind it and the history for its charts."""
    row = conn.execute(
        f"""SELECT p.*, s.name AS supplier, s.lead_days, ({OPEN_ORDER}) AS on_order,
                   d.id AS decision_id, d.action, d.headline, d.explanation, d.caution, d.decided_by,
                   d.rules_action, d.facts
            FROM products p
            JOIN suppliers s ON s.id = p.supplier_id
            LEFT JOIN decisions d ON d.product_id = p.id AND d.check_id = (SELECT MAX(id) FROM checks)
            WHERE p.id = ?""",
        (product_id,),
    ).fetchone()
    if row is None:
        return None
    result = dict(row) | {"on_order": row["on_order"] or 0, "facts": json.loads(row["facts"] or "null")}
    result["history"] = _history(conn, product_id)
    result["steps"] = _steps(conn, "product_id = ?", product_id)
    return result


def agent_log(conn: sqlite3.Connection) -> dict:
    """What the agent did in its latest check, and what it remembers."""
    notes = conn.execute(
        """SELECT n.id, n.day, n.source, n.text, p.name AS product FROM notes n
           LEFT JOIN products p ON p.id = n.product_id ORDER BY n.id DESC"""
    )
    return {"steps": _steps(conn, "1"), "notes": [dict(row) for row in notes]}


def _steps(conn: sqlite3.Connection, where: str, *args) -> list[dict]:
    rows = conn.execute(
        f"""SELECT kind, tool, product_id, title, detail FROM steps
            WHERE check_id = (SELECT MAX(id) FROM checks) AND {where} ORDER BY id""",
        args,
    )
    return [dict(row) for row in rows]


def _history(conn: sqlite3.Connection, product_id: int) -> dict:
    today = db.today(conn)
    sales = conn.execute(
        "SELECT * FROM sales WHERE product_id = ? AND day >= ? ORDER BY day",
        (product_id, (today - timedelta(days=CHART_DAYS)).isoformat()),
    ).fetchall()
    days = [row["day"] for row in sales]
    changes: dict[str, list] = {}
    for row in conn.execute(
        "SELECT competitor, day, price_cents FROM competitor_prices WHERE product_id = ? ORDER BY day", (product_id,)
    ):
        changes.setdefault(row["competitor"], []).append((row["day"], row["price_cents"]))

    def price_on(competitor: str, day: str) -> int | None:
        return next((price for since, price in reversed(changes[competitor]) if since <= day), None)

    return {
        "days": days,
        "units": [row["units"] for row in sales],
        "sold_out": [row["closing_stock"] == 0 for row in sales],
        "stock": [row["closing_stock"] for row in sales],
        "our_price": [row["price_cents"] for row in sales],
        "competitors": {name: [price_on(name, day) for day in [*days, today.isoformat()]] for name in sorted(changes)},
    }


def history(conn: sqlite3.Connection) -> dict:
    """Everything already decided: orders and price changes."""
    return {
        "orders": [order_form(conn, row) for row in _rows(conn, "purchase_orders", "o.status != 'pending'")],
        "price_changes": [price_tag(conn, row) for row in _rows(conn, "price_changes", "o.status != 'pending'")],
    }


def _rows(conn: sqlite3.Connection, table: str, where: str) -> list[sqlite3.Row]:
    return conn.execute(
        f"""SELECT o.*, p.name, p.sku, p.category, p.pack_size, p.cost_cents, p.regular_price_cents,
                   s.name AS supplier, s.email AS supplier_email, s.lead_days,
                   d.headline, d.facts FROM {table} o
            JOIN products p ON p.id = o.product_id
            JOIN suppliers s ON s.id = p.supplier_id
            LEFT JOIN decisions d ON d.id = o.decision_id
            WHERE {where} ORDER BY COALESCE(o.decided_day, o.created_day) DESC, o.id DESC"""
    ).fetchall()


def order_form(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """A purchase order with everything needed to send it."""
    facts = json.loads(row["facts"]) if row["facts"] else None
    arrives = row["arrives_day"] or (db.today(conn) + timedelta(days=row["lead_days"])).isoformat()
    keys = ("id", "product_id", "name", "sku", "supplier", "supplier_email", "quantity", "pack_size")
    keys += ("unit_cost_cents", "status", "created_day", "decided_day", "headline")
    return {key: row[key] for key in keys} | {
        "kind": "order",
        "number": f"PO-{1000 + row['id']}",
        "total_cents": row["quantity"] * row["unit_cost_cents"],
        "arrives_day": arrives,
        "worth_cents": facts["order"]["worth_cents"] if facts else 0,
    }


def price_tag(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    facts = json.loads(row["facts"])
    match = facts["price_match"]
    keys = ("id", "product_id", "name", "sku", "competitor", "old_price_cents", "new_price_cents", "cost_cents")
    keys += ("regular_price_cents", "status", "created_day", "decided_day", "ended_day", "headline")
    return {key: row[key] for key in keys} | {
        "kind": "price",
        "worth_cents": match["profit_if_matched_cents"] - match["profit_if_held_cents"],
    }
