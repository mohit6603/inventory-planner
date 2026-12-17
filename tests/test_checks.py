import time
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import TODAY, change, query

from app import agent, approvals, checks, config, db, simulator


def pending(table="purchase_orders"):
    return query(f"SELECT * FROM {table} WHERE status = 'pending' ORDER BY id")


def decide(kind, row_id, approve=True):
    with db.writing() as conn:
        (approvals.decide_order if kind == "order" else approvals.decide_price)(conn, row_id, approve)


def stock(product_id):
    return query("SELECT stock FROM products WHERE id = ?", product_id)[0]["stock"]


def test_nothing_happens_without_approval(store):
    prices = query("SELECT id, price_cents, stock FROM products")
    checks.check()
    assert pending() and pending("price_changes")
    assert query("SELECT id, price_cents, stock FROM products") == prices


def test_an_approved_order_arrives_after_the_lead_time_and_not_before(store):
    checks.check()
    order = pending()[0]
    lead = query("SELECT lead_days FROM suppliers WHERE id = ?", order["supplier_id"])[0]["lead_days"]
    decide("order", order["id"])
    row = query("SELECT * FROM purchase_orders WHERE id = ?", order["id"])[0]
    assert row["arrives_day"] == (TODAY + timedelta(days=lead)).isoformat()

    for _ in range(lead - 1):
        checks.next_day()
    assert query("SELECT status FROM purchase_orders WHERE id = ?", order["id"])[0]["status"] == "approved"
    before = stock(order["product_id"])
    with db.writing() as conn:
        simulator.next_day(conn)
    sold = query("SELECT units FROM sales WHERE product_id = ? ORDER BY day DESC LIMIT 1", order["product_id"])
    assert stock(order["product_id"]) == before - sold[0]["units"] + order["quantity"]
    assert query("SELECT status FROM purchase_orders WHERE id = ?", order["id"])[0]["status"] == "received"


def test_deciding_twice_is_refused(store):
    checks.check()
    order = pending()[0]
    decide("order", order["id"])
    with pytest.raises(approvals.AlreadyHandled):
        decide("order", order["id"], approve=False)


def test_checking_again_replaces_suggestions_instead_of_piling_them_up(store):
    checks.check()
    first = pending()
    checks.check()
    second = pending()
    assert [o["product_id"] for o in first] == [o["product_id"] for o in second]
    assert {o["id"] for o in first}.isdisjoint(o["id"] for o in second)  # an old number never means a new order


def test_an_approved_order_is_not_suggested_again(store):
    checks.check()
    order = pending()[0]
    decide("order", order["id"])
    checks.check()
    assert order["product_id"] not in [o["product_id"] for o in pending()]


def test_a_rejected_order_stays_away_for_three_days_then_returns(store):
    checks.check()
    order = pending()[0]
    decide("order", order["id"], approve=False)

    def considered():
        latest = "SELECT rules_action FROM decisions WHERE product_id = ? ORDER BY check_id DESC LIMIT 1"
        return query(latest, order["product_id"])[0]["rules_action"] == "reorder"

    for _ in range(2):
        checks.next_day()
        assert not considered()
    checks.next_day()
    assert considered()  # whether there is money for it that day is another matter


def test_a_decision_made_while_a_check_runs_is_respected(store, monkeypatch):
    checks.check()
    order = pending()[0]
    real = checks._let_agent_decide

    def slow(*args):
        decide("order", order["id"])  # a person clicks Approve while the agent is still thinking
        return real(*args)

    monkeypatch.setattr(checks, "_let_agent_decide", slow)
    checks.check()
    assert order["product_id"] not in [o["product_id"] for o in pending()]
    assert query("SELECT status FROM purchase_orders WHERE id = ?", order["id"])[0]["status"] == "approved"


def test_a_price_match_ends_when_nobody_is_cheaper(store):
    checks.check()
    cut = pending("price_changes")[0]
    decide("price", cut["id"])

    def price():
        return query("SELECT price_cents FROM products WHERE id = ?", cut["product_id"])[0]["price_cents"]

    assert price() == cut["new_price_cents"]
    checks.check()
    assert price() == cut["new_price_cents"]  # the competitor is still cheaper, so the match stays

    change(
        "UPDATE competitor_prices SET price_cents = ? WHERE product_id = ?",
        cut["old_price_cents"] + 500,
        cut["product_id"],
    )
    checks.check()
    assert price() == cut["old_price_cents"]
    assert query("SELECT status FROM price_changes WHERE id = ?", cut["id"])[0]["status"] == "ended"


def test_only_one_check_runs_at_a_time(store):
    checks.start(lambda: time.sleep(0.3))
    with pytest.raises(checks.Busy):
        checks.start(checks.check)
    time.sleep(0.5)
    assert not checks.progress.running


def test_a_crash_is_reported_and_does_not_block_the_next_check(store):
    checks.start(lambda: 1 / 0)
    time.sleep(0.2)
    assert checks.progress.error and not checks.progress.running
    checks.start(lambda: None)
    time.sleep(0.2)
    assert checks.progress.error is None


def test_the_daily_check_runs_once_a_day_even_after_a_long_sleep(store):
    change("INSERT INTO meta VALUES ('last_daily_check', '2026-01-01')")
    assert checks.daily_check_is_due()
    checks.daily()
    assert not checks.daily_check_is_due()
    assert query("SELECT value FROM meta WHERE key = 'today'")[0]["value"] == (TODAY + timedelta(days=1)).isoformat()


def test_starting_over_keeps_the_count_of_agent_runs(store):
    today = datetime.now(UTC).date().isoformat()
    change("INSERT INTO meta VALUES ('agent_runs', ?)", f"{today}|7")
    checks.open_fresh_store()
    assert query("SELECT value FROM meta WHERE key = 'agent_runs'")[0]["value"] == f"{today}|7"
    assert query("SELECT value FROM meta WHERE key = 'today'")[0]["value"] == today


def test_the_daily_limit_on_runs_holds(store, monkeypatch):
    monkeypatch.setattr(config, "AGENT_RUNS_PER_DAY", 2)
    checks._count_run()
    checks._count_run()
    with pytest.raises(agent.Unavailable, match="limit of 2"):
        checks._count_run()


def test_orders_never_add_up_to_more_than_the_buying_limit(store):
    checks.check()
    assert 0 < sum(o["quantity"] * o["unit_cost_cents"] for o in pending()) <= config.BUYING_LIMIT_CENTS
    waiting = query("SELECT * FROM decisions WHERE headline LIKE 'Wait with this order%'")
    assert waiting and all(d["action"] == "do_nothing" for d in waiting)


def test_money_approved_today_counts_towards_the_limit(store):
    checks.check()
    for order in pending():
        decide("order", order["id"])
    spent = sum(o["quantity"] * o["unit_cost_cents"] for o in query("SELECT * FROM purchase_orders WHERE decision_id"))
    checks.check()
    again = sum(o["quantity"] * o["unit_cost_cents"] for o in pending())
    assert spent + again <= config.BUYING_LIMIT_CENTS


def test_a_month_of_approving_everything_keeps_the_shelves_full(store):
    """The whole loop, day after day: this is what would break if any step double-counted."""
    checks.check()
    for _ in range(30):
        for order in pending():
            decide("order", order["id"])
        for cut in pending("price_changes"):
            decide("price", cut["id"])
        checks.next_day()
    last_two_weeks = (TODAY + timedelta(days=16)).isoformat()
    shelf = query("SELECT AVG(closing_stock > 0) AS full FROM sales WHERE day >= ?", last_two_weeks)[0]["full"]
    assert shelf > 0.98
    assert date.fromisoformat(query("SELECT MAX(day) AS d FROM sales")[0]["d"]) == TODAY + timedelta(days=29)
