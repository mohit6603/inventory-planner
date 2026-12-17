"""The pretend store: shoppers, competitors and deliveries.

This module stands in for the outside world so the demo has something to react to. The planner never
imports it and only sees what a real shop would see: sales, stock and prices. To run a real store, replace
this module with one that fills the same tables from your shop platform and a price-tracking service.
"""

import sqlite3
from datetime import date, timedelta

import numpy as np

from . import db
from .catalog import CATEGORIES, COMPETITORS, email_for
from .config import HISTORY_DAYS

WORLD_DAYS = 1500  # how far the pretend future has been written; it repeats after that


class World:
    """Everything the store cannot control, fixed in advance by one seed so every demo is repeatable."""

    def __init__(self, seed: int):
        self.seed = seed
        rng = np.random.default_rng(seed)
        items = [(category, item) for category in CATEGORIES for item in category.products]
        n = len(items)

        self.weekday = np.array([c.weekday_pattern for c, _ in items]) * rng.normal(1, 0.04, (n, 7))
        self.sensitivity = np.array([c.price_sensitivity for c, _ in items]) * rng.uniform(0.75, 1.25, n)
        self.interest = self._interest(rng, np.array([item[3] for _, item in items]))
        self.competitor_prices = self._competitor_prices(rng, [round(item[1] * 100) for _, item in items])

    def _interest(self, rng, typical) -> np.ndarray:
        """[day, product] units a typical day would sell: slow drift, plus the odd product taking off."""
        days = np.arange(WORLD_DAYS)
        drift = np.zeros((WORLD_DAYS, len(typical)))
        steps = rng.normal(0, 0.02, drift.shape)
        for day in days[1:]:  # wanders, but is always pulled back towards normal
            drift[day] = 0.985 * drift[day - 1] + steps[day]
        interest = typical * np.exp(drift)
        for p in range(len(typical)):
            start = rng.integers(0, 600)
            while start < WORLD_DAYS:  # a surge builds over a week or two, then fades
                size, length = rng.uniform(0.5, 1.2), rng.uniform(8, 16)
                interest[:, p] *= 1 + size * np.exp(-(((days - start) / length) ** 2))
                start += rng.integers(300, 900)
        return interest

    def _competitor_prices(self, rng, our_prices) -> np.ndarray:
        """[day, product, competitor] cents: steady near our price, with sales that come and go."""
        prices = np.empty((WORLD_DAYS, len(our_prices), len(COMPETITORS)), dtype=int)
        for p, ours in enumerate(our_prices):
            for c in range(len(COMPETITORS)):
                regular = charm(ours * rng.uniform(0.99, 1.12))
                prices[:, p, c] = regular
                start = rng.integers(0, 570)
                while start < WORLD_DAYS:
                    length = rng.integers(8, 28)
                    prices[start : start + length, p, c] = charm(regular * rng.uniform(0.66, 0.90))
                    start += length + rng.integers(200, 900)
        return prices

    def shoppers_want(self, day_number: int, day: date, our_prices: np.ndarray) -> np.ndarray:
        """Units shoppers would buy today if the shelves never ran out."""
        rng = np.random.default_rng([self.seed, day_number])
        i = day_number % WORLD_DAYS
        gap = our_prices / self.competitor_prices[i].min(axis=1) - 1
        appeal = np.exp(-self.sensitivity * np.clip(gap, -0.08, 0.6))
        mood = rng.normal(1, 0.12, len(our_prices)).clip(0.5)
        return rng.poisson(self.interest[i] * self.weekday[:, day.weekday()] * appeal * mood)


def charm(cents: float) -> int:
    """Round to a price ending in .99."""
    return max(round((cents + 1) / 100), 1) * 100 - 1


# --- Opening the store ----------------------------------------------------------------------------


def open_store(conn: sqlite3.Connection, today: date, seed: int = 158, history_days: int = HISTORY_DAYS) -> None:
    """Fill an empty database with 18 weeks of history, run by a manager who reorders by gut feel."""
    world = World(seed)
    rng = np.random.default_rng([seed, 99])
    first_day = today - timedelta(days=history_days)
    conn.executemany(
        "INSERT INTO meta VALUES (?, ?)",
        [("today", today.isoformat()), ("first_day", first_day.isoformat()), ("seed", str(seed))],
    )

    items = []
    for supplier_id, category in enumerate(CATEGORIES, 1):
        conn.execute(
            "INSERT INTO suppliers VALUES (?, ?, ?, ?)",
            (supplier_id, category.supplier, email_for(category.supplier), category.lead_days),
        )
        for number, (name, price, cost, typical, pack) in enumerate(category.products, 1):
            sku = f"{category.code}-{number:02d}"
            items.append((sku, name, category, supplier_id, round(price * 100), round(cost * 100), typical, pack))

    n = len(items)
    prices = np.array([item[4] for item in items])
    typical = np.array([item[6] for item in items])
    packs = np.array([item[7] for item in items])
    lead = np.array([item[2].lead_days for item in items])

    # The old manager: orders about a month's worth, often late for some products, and left two days ago.
    often_late = rng.random(n) < 0.15
    reorder_at = typical * np.where(often_late, lead * rng.uniform(0.2, 0.8, n), lead + rng.uniform(2, 10, n))
    order_size = np.ceil(typical * rng.uniform(22, 38, n) / packs).astype(int) * packs
    stock = (reorder_at + order_size * rng.uniform(0, 1, n)).astype(int)
    on_order = np.zeros(n, dtype=int)
    deliveries: dict[int, list[tuple[int, int]]] = {}
    sales, open_orders = [], []

    for i in range(history_days):
        day = first_day + timedelta(days=i)
        for p, quantity in deliveries.pop(i, []):
            stock[p] += quantity
            on_order[p] -= quantity
        sold = np.minimum(world.shoppers_want(i, day, prices), stock)
        stock = stock - sold
        sales += [(p + 1, day.isoformat(), int(sold[p]), int(prices[p]), int(stock[p])) for p in range(n)]
        if i < history_days - 2:
            for p in np.flatnonzero(stock + on_order <= reorder_at).tolist():
                quantity, arrives = int(order_size[p]), i + int(lead[p])
                on_order[p] += quantity
                deliveries.setdefault(arrives, []).append((p, quantity))
                if arrives >= history_days:
                    open_orders.append((p, quantity, day, first_day + timedelta(days=arrives)))

    conn.executemany(
        "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (p + 1, sku, name, category.name, supplier_id, cost, price, price, int(stock[p]), pack)
            for p, (sku, name, category, supplier_id, price, cost, _, pack) in enumerate(items)
        ],
    )
    conn.executemany("INSERT INTO sales VALUES (?, ?, ?, ?, ?)", sales)
    _log_sales(conn, day, int(sold.sum()), int((sold * prices).sum()))
    for i in range(history_days + 1):  # this morning's competitor prices are already visible
        _record_competitor_prices(conn, world, i, first_day + timedelta(days=i), announce=i == history_days)
    conn.executemany(
        """INSERT INTO purchase_orders
           (product_id, supplier_id, quantity, unit_cost_cents, status, created_day, decided_day, arrives_day)
           VALUES (?, ?, ?, ?, 'approved', ?, ?, ?)""",
        [
            (
                p + 1,
                items[p][3],
                quantity,
                items[p][5],
                placed.isoformat(),
                placed.isoformat(),
                due.isoformat(),
            )
            for p, quantity, placed, due in open_orders
        ],
    )
    _receive_deliveries(conn, today)


# --- One more day ---------------------------------------------------------------------------------


def next_day(conn: sqlite3.Connection) -> date:
    """Trade for one day, then move the calendar to the next morning: deliveries in, competitor prices updated."""
    today = db.today(conn)
    first_day = date.fromisoformat(db.get_meta(conn, "first_day"))
    world = World(int(db.get_meta(conn, "seed")))
    day_number = (today - first_day).days

    products = conn.execute("SELECT id, name, price_cents, stock FROM products ORDER BY id").fetchall()
    prices = np.array([row["price_cents"] for row in products])
    wanted = world.shoppers_want(day_number, today, prices)
    revenue = units = 0
    for row, want in zip(products, wanted, strict=True):
        sold = min(int(want), row["stock"])
        left = row["stock"] - sold
        units += sold
        revenue += sold * row["price_cents"]
        conn.execute(
            "INSERT INTO sales VALUES (?, ?, ?, ?, ?)",
            (row["id"], today.isoformat(), sold, row["price_cents"], left),
        )
        if sold:
            conn.execute("UPDATE products SET stock = ? WHERE id = ?", (left, row["id"]))
            if left == 0:
                db.log(conn, today, "sold_out", f"{row['name']} sold out.", row["id"])
    _log_sales(conn, today, units, revenue)

    tomorrow = today + timedelta(days=1)
    db.set_meta(conn, "today", tomorrow.isoformat())
    _receive_deliveries(conn, tomorrow)
    _record_competitor_prices(conn, world, day_number + 1, tomorrow, announce=True)
    return tomorrow


def _log_sales(conn: sqlite3.Connection, day: date, units: int, revenue_cents: int) -> None:
    db.log(conn, day, "sales", f"Sold {units:,} items for ${revenue_cents / 100:,.0f}.")


def _receive_deliveries(conn: sqlite3.Connection, day: date) -> None:
    due = conn.execute(
        """SELECT o.id, o.product_id, o.quantity, p.name FROM purchase_orders o
           JOIN products p ON p.id = o.product_id
           WHERE o.status = 'approved' AND o.arrives_day <= ?""",
        (day.isoformat(),),
    ).fetchall()
    for order in due:
        conn.execute("UPDATE products SET stock = stock + ? WHERE id = ?", (order["quantity"], order["product_id"]))
        conn.execute("UPDATE purchase_orders SET status = 'received' WHERE id = ?", (order["id"],))
        db.log(conn, day, "delivery", f"{order['quantity']} × {order['name']} delivered.", order["product_id"])


def _record_competitor_prices(conn, world: World, day_number: int, day: date, announce: bool = False) -> None:
    """Store only the prices that changed since yesterday, like a price tracker would."""
    now = world.competitor_prices[day_number % WORLD_DAYS]
    before = world.competitor_prices[(day_number - 1) % WORLD_DAYS] if day_number else np.zeros_like(now)
    for p, c in np.argwhere(now != before):
        price, competitor = int(now[p, c]), COMPETITORS[c]
        conn.execute(
            "INSERT INTO competitor_prices VALUES (?, ?, ?, ?)",
            (int(p) + 1, competitor, day.isoformat(), price),
        )
        if announce and price < before[p, c]:
            name = conn.execute("SELECT name FROM products WHERE id = ?", (int(p) + 1,)).fetchone()["name"]
            text = f"{competitor} cut {name} from ${before[p, c] / 100:.2f} to ${price / 100:.2f}."
            db.log(conn, day, "price_cut", text, int(p) + 1)
