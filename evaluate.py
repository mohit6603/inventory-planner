"""How good is it? Measures the forecast, then the whole loop, on simulated stores that were not used for tuning.

    uv run python evaluate.py

The stores are made up, so this shows the method works as designed. It does not predict results for a real shop.
"""

import tempfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from app import approvals, checks, config, db, planner, simulator

STORES = range(500, 510)
START = date(2027, 1, 4)
DAYS = 60

config.AGENT_API_KEY = ""  # measure the arithmetic and the built-in rules, without an AI model


def forecast_error() -> None:
    """Forecast the next two weeks, let them happen, compare. The model never sees those days."""
    model, repeat, inside = [], [], []
    for seed in STORES:
        db.create(lambda conn, seed=seed: simulator.open_store(conn, START, seed))
        with db.reading() as conn:
            found = planner.assess(conn).assessments
            last = conn.execute(
                "SELECT SUM(units) AS n FROM sales WHERE day >= ? GROUP BY product_id ORDER BY product_id",
                ((START - timedelta(days=14)).isoformat(),),
            ).fetchall()
        prices = np.array([a.price_cents for a in found])
        world, first = simulator.World(seed), config.HISTORY_DAYS
        wanted = sum(world.shoppers_want(first + i, START + timedelta(days=i), prices) for i in range(14))
        for a, before, truth in zip(found, last, wanted, strict=True):
            if truth >= 20:  # below that, one sale more or less swings the percentage too much
                model.append(abs(a.next_14_days - truth) / truth)
                repeat.append(abs(before["n"] - truth) / truth)
                inside.append(a.next_14_days_low <= truth <= a.next_14_days_high)
    print(f"Forecast for the next two weeks, {len(model)} products in {len(STORES)} stores")
    print(f"  average error                            {np.mean(model):6.1%}")
    print(f"  average error of repeating the last two  {np.mean(repeat):6.1%}")
    print(f"  truth inside the 80% range               {np.mean(inside):6.1%}")


def whole_loop() -> None:
    """Approve every suggestion for two months, next to the old manager in exactly the same world."""
    print(f"\nRunning the store for {DAYS} days")
    print(f"  {'':24}{'sales lost':>12}{'sold out':>12}{'stock value':>14}")
    for who, play in (("with the planner", _with_planner), ("the old way", _old_way)):
        lost, empty, value = np.mean([play(seed) for seed in STORES], axis=0)
        print(f"  {who:24}{lost:12.1%}{empty:12.1%}{value:14,.0f}")


def _with_planner(seed: int) -> tuple[float, float, float]:
    db.create(lambda conn: simulator.open_store(conn, START, seed))
    checks.check()
    for _ in range(DAYS):
        with db.writing() as conn:
            for table, decide in (
                ("purchase_orders", approvals.decide_order),
                ("price_changes", approvals.decide_price),
            ):
                for row in conn.execute(f"SELECT id FROM {table} WHERE status = 'pending'").fetchall():
                    decide(conn, row["id"], True)
        checks.next_day()
    return _score(seed)


def _old_way(seed: int) -> tuple[float, float, float]:
    end, history = START + timedelta(days=DAYS), config.HISTORY_DAYS + DAYS
    db.create(lambda conn: simulator.open_store(conn, end, seed, history))
    return _score(seed)


def _score(seed: int) -> tuple[float, float, float]:
    """Share of wanted units not sold, share of product-days sold out, average stock value in dollars."""
    with db.reading() as conn:
        rows = conn.execute(
            """SELECT s.*, p.cost_cents FROM sales s JOIN products p ON p.id = s.product_id
               WHERE day >= ? ORDER BY day, product_id""",
            (START.isoformat(),),
        ).fetchall()
    world, wanted = simulator.World(seed), 0
    for i in range(DAYS):
        prices = np.array([row["price_cents"] for row in rows[i * 100 : (i + 1) * 100]])
        wanted += world.shoppers_want(config.HISTORY_DAYS + i, START + timedelta(days=i), prices).sum()
    sold = sum(row["units"] for row in rows)
    value = sum(row["closing_stock"] * row["cost_cents"] for row in rows) / 100 / DAYS
    return 1 - sold / wanted, np.mean([row["closing_stock"] == 0 for row in rows]), value


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        config.DATA_DIR, config.DB_PATH = Path(folder), Path(folder) / "evaluate.db"
        forecast_error()
        whole_loop()
