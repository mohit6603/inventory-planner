"""What happens when a person says yes or no. Nothing is ordered and no price moves without going through here."""

import sqlite3
from datetime import timedelta

from . import db
from .config import UNDERCUT_GAP


class AlreadyHandled(Exception):
    """Someone else got there first, or a newer check replaced the suggestion."""


def decide_order(conn: sqlite3.Connection, order_id: int, approve: bool, reason: str = "") -> None:
    order = _pending(conn, "purchase_orders", order_id)
    today = db.today(conn)
    if not approve:
        _close(conn, "purchase_orders", order_id, "rejected")
        _remember(conn, order, f"an order of {order['quantity']}", reason)
        return
    supplier = conn.execute("SELECT * FROM suppliers WHERE id = ?", (order["supplier_id"],)).fetchone()
    arrives = today + timedelta(days=supplier["lead_days"])
    _close(conn, "purchase_orders", order_id, "approved")
    conn.execute("UPDATE purchase_orders SET arrives_day = ? WHERE id = ?", (arrives.isoformat(), order_id))
    name = _product(conn, order)["name"]
    db.log(
        conn,
        today,
        "ordered",
        f"Ordered {order['quantity']} × {name} from {supplier['name']}.",
        order["product_id"],
    )


def decide_price(conn: sqlite3.Connection, change_id: int, approve: bool, reason: str = "") -> None:
    change = _pending(conn, "price_changes", change_id)
    if not approve:
        _close(conn, "price_changes", change_id, "rejected")
        _remember(conn, change, f"a price of ${change['new_price_cents'] / 100:.2f}", reason)
        return
    _close(conn, "price_changes", change_id, "approved")
    _set_price(conn, change["product_id"], change["new_price_cents"])
    name = _product(conn, change)["name"]
    text = f"{name} now ${change['new_price_cents'] / 100:.2f}, matching {change['competitor']}."
    db.log(conn, db.today(conn), "price_set", text, change["product_id"])


def end_finished_price_matches(conn: sqlite3.Connection) -> None:
    """A price match is temporary. Put the regular price back once no competitor undercuts it any more.

    Approving a match approves this too, so prices cannot creep down one sale at a time.
    """
    today = db.today(conn)
    matched = conn.execute("SELECT * FROM products WHERE price_cents < regular_price_cents").fetchall()
    for product in matched:
        cheapest = conn.execute(
            """SELECT MIN(price_cents) AS price FROM competitor_prices c
               WHERE product_id = ? AND day = (SELECT MAX(day) FROM competitor_prices
                                               WHERE product_id = c.product_id AND competitor = c.competitor)""",
            (product["id"],),
        ).fetchone()["price"]
        if product["regular_price_cents"] > cheapest * (1 + UNDERCUT_GAP):
            continue
        _set_price(conn, product["id"], product["regular_price_cents"])
        conn.execute(
            "UPDATE price_changes SET status = 'ended', ended_day = ? WHERE product_id = ? AND status = 'approved'",
            (today.isoformat(), product["id"]),
        )
        text = f"{product['name']} back to ${product['regular_price_cents'] / 100:.2f}: nobody is cheaper any more."
        db.log(conn, today, "price_restored", text, product["id"])


def _remember(conn, row: sqlite3.Row, what: str, reason: str) -> None:
    """The owner's reason becomes one of the agent's notes."""
    if reason := reason.strip():
        name = _product(conn, row)["name"]
        db.add_note(conn, "owner", f"Turned down {what} for {name}: {reason}", row["product_id"])


def _pending(conn, table: str, row_id: int) -> sqlite3.Row:
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
    if row is None:
        raise KeyError(row_id)
    if row["status"] != "pending":
        raise AlreadyHandled(row["status"])
    return row


def _close(conn, table: str, row_id: int, status: str) -> None:
    conn.execute(
        f"UPDATE {table} SET status = ?, decided_day = ? WHERE id = ?",
        (status, db.today(conn).isoformat(), row_id),
    )


def _set_price(conn, product_id: int, cents: int) -> None:
    conn.execute("UPDATE products SET price_cents = ? WHERE id = ?", (cents, product_id))


def _product(conn, row) -> sqlite3.Row:
    return conn.execute("SELECT * FROM products WHERE id = ?", (row["product_id"],)).fetchone()
