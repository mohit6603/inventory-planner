import numpy as np
from conftest import change, query

from app import db, planner, rules
from app.config import MIN_MARGIN


def look(product_id):
    with db.reading() as conn:
        return next(a for a in planner.assess(conn).assessments if a.product_id == product_id)


def set_rival_price(product_id, cents, day="2026-12-17"):
    for rival in query("SELECT DISTINCT competitor FROM competitor_prices"):
        change(
            "INSERT OR REPLACE INTO competitor_prices VALUES (?, ?, ?, ?)", product_id, rival["competitor"], day, cents
        )


def healthy_product():
    """Plenty of stock, nothing on the way, no cheaper competitor."""
    with db.reading() as conn:
        for a in planner.assess(conn).assessments:
            if not a.flagged and a.on_order == 0 and a.runs_out_on is None:
                return a
    raise AssertionError("the demo store has no healthy product")


def test_running_low_leads_to_an_order_in_full_packs(store):
    a = healthy_product()
    assert a.order is None
    change("UPDATE products SET stock = 1 WHERE id = ?", a.product_id)
    low = look(a.product_id)
    assert low.order.quantity % low.pack_size == 0
    assert low.stock + low.order.quantity >= low.stock_target > low.reorder_point
    assert low.order.quantity - low.pack_size + low.stock < low.stock_target  # not a pack more than needed
    assert low.order.total_cents == low.order.quantity * low.cost_cents
    assert rules.choose(low) == "reorder"


def test_stock_already_on_the_way_is_not_ordered_twice(store):
    a = healthy_product()
    change("UPDATE products SET stock = 1 WHERE id = ?", a.product_id)
    change(
        """INSERT INTO purchase_orders (product_id, supplier_id, quantity, unit_cost_cents, status, created_day,
                                        decided_day, arrives_day)
           VALUES (?, ?, 5000, 100, 'approved', '2026-12-16', '2026-12-16', '2026-12-20')""",
        a.product_id,
        a.supplier_id,
    )
    waiting = look(a.product_id)
    assert waiting.on_order == 5000
    assert waiting.order is None


def test_a_profitable_price_match_is_suggested(store):
    a = healthy_product()
    set_rival_price(a.product_id, round(a.price_cents * 0.93))
    cut = look(a.product_id)
    assert cut.undercut is not None
    assert cut.price_match.price_cents == cut.undercut.price_cents < a.price_cents
    assert rules.choose(cut) == "lower_price"


def test_never_sells_below_the_minimum_margin(store):
    a = healthy_product()
    set_rival_price(a.product_id, round(a.cost_cents * 1.02))
    cut = look(a.product_id)
    assert cut.undercut.why_not_match == "margin"
    assert cut.price_match is None
    assert rules.choose(cut) == "do_nothing"
    floor = cut.undercut.floor_cents
    assert floor * (1 - MIN_MARGIN) >= a.cost_cents
    assert (floor - 100) * (1 - MIN_MARGIN) < a.cost_cents  # and it is the lowest such price


def test_running_out_beats_cutting_the_price(store):
    a = healthy_product()
    set_rival_price(a.product_id, round(a.price_cents * 0.93))
    change("UPDATE products SET stock = 2 WHERE id = ?", a.product_id)
    both = look(a.product_id)
    assert both.undercut is not None and both.order is not None
    assert rules.choose(both) == "reorder"
    assert both.price_match is None or both.price_match.gain_cents <= 0  # nothing to sell at the lower price


def test_a_product_nobody_else_sells_is_never_undercut(store):
    a = healthy_product()
    change("DELETE FROM competitor_prices WHERE product_id = ?", a.product_id)
    alone = look(a.product_id)
    assert alone.competitors == {} and alone.undercut is None
    assert alone.next_14_days > 0


def test_a_small_price_difference_is_ignored(store):
    a = healthy_product()
    set_rival_price(a.product_id, round(a.price_cents * 0.97))
    assert look(a.product_id).undercut is None


def test_run_down_counts_deliveries_and_never_sells_what_is_not_there():
    sold, closing = planner.run_down(np.array([4.0, 4, 4, 4]), stock=6, arrivals={2: 5})
    assert sold.tolist() == [4, 2, 4, 1]
    assert closing.tolist() == [2, 0, 1, 0]


def test_every_flagged_product_gets_a_readable_reason(store):
    with db.reading() as conn:
        view = planner.assess(conn)
    for a in view.assessments:
        d = rules.decide(a)
        assert d.headline and d.explanation.endswith(".")
        assert "None" not in d.headline + d.explanation and ".." not in d.explanation
