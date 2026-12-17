"""The agent: the real loop, tools and rules, with a scripted stand-in for the AI model."""

import json

import pytest
from conftest import change, query

from app import agent, approvals, checks, config, db, planner, rules
from app.toolbox import CLAIMS_IT_IS_DONE, Toolbox


def results(messages):
    """What the tools answered so far, oldest first."""
    return [m["content"] for m in messages if m["role"] == "tool"]


def words(headline="A headline", reason="A reason."):
    return {"headline": headline, "reason": reason}


def leave_everything(messages):
    """The laziest agent that still does its job: scan, change nothing, finish."""
    if len(results(messages)) == 0:
        return [("scan_store", {})]
    if len(results(messages)) == 1:
        products = json.loads(results(messages)[0])["needs_a_decision"]
        return [("no_change_today", {"sku": p["sku"], **words()}) for p in products]
    return [("finish", {"summary": "All quiet."})]


@pytest.fixture
def toolbox(store):
    with db.reading() as conn:
        return Toolbox(planner.assess(conn))


def use(toolbox, name, **arguments):
    text, step = toolbox.use(name, json.dumps(arguments))
    return text, step.kind


def product(toolbox, name):
    return next(a for a in toolbox.products.values() if a.name == name)


# --- The loop -------------------------------------------------------------------------------------


def test_it_works_in_a_loop_until_it_decides_it_is_done(store, model):
    model.plan = leave_everything
    checks.check()
    check = query("SELECT * FROM checks")[0]
    assert (check["decided_by"], check["model"], check["summary"], check["note"]) == (
        "agent",
        "best",
        "All quiet.",
        None,
    )
    assert len(model.requests) == 4  # scan, decide, a refused finish with doubts, finish
    flagged = query("SELECT * FROM decisions WHERE flagged")
    assert flagged and all(d["decided_by"] == "agent" for d in flagged)


def test_every_step_is_recorded_for_people_to_read(store, model):
    model.plan = leave_everything
    checks.check()
    steps = query("SELECT * FROM steps ORDER BY id")
    assert steps[0]["title"].startswith("Scanned the store")
    assert [s["kind"] for s in steps].count("refused") == 1
    assert all(s["title"] and s["detail"] for s in steps)


def test_what_it_leaves_open_is_decided_by_the_rules(store, model):
    model.plan = lambda messages: [("scan_store", {})] if not results(messages) else "I am done."
    checks.check()
    check = query("SELECT * FROM checks")[0]
    assert check["decided_by"] == "rules"
    assert len(query("SELECT * FROM decisions")) == 100
    assert query("SELECT * FROM purchase_orders WHERE status = 'pending'")


def test_an_agent_that_never_stops_is_stopped(store, model):
    model.plan = lambda messages: [("scan_store", {})]
    checks.check()
    assert len(model.requests) == config.AGENT_MAX_TURNS
    assert "did not finish" in query("SELECT note FROM checks")[0]["note"]


# --- Free models are often busy -------------------------------------------------------------------


def test_a_backup_model_takes_over(store, model):
    model.plan = leave_everything
    daily = {"error": {"code": 429, "message": "Quota GenerateRequestsPerDayPerProjectPerModel. Please retry in 3.2s."}}
    model.broken["best"] = (429, daily)
    checks.check()
    assert query("SELECT model, decided_by FROM checks")[0] == {"model": "backup", "decided_by": "agent"}
    assert sum(r["model"] == "best" for r in model.requests) == 1  # used up for today, so not asked again


def test_when_every_model_is_down_the_rules_take_over(store, model):
    for name in config.AGENT_MODELS:
        model.broken[name] = (503, {"error": {"message": "high demand"}})
    checks.check()
    check = query("SELECT * FROM checks")[0]
    assert check["decided_by"] == "rules" and "overloaded" in check["note"]
    assert query("SELECT * FROM purchase_orders WHERE status = 'pending'")


def test_a_refused_key_is_reported_plainly(store, model):
    model.broken["best"] = (401, {"error": {"message": "bad key"}})
    checks.check()
    assert "did not accept the key" in query("SELECT note FROM checks")[0]["note"]


def test_signatures_go_back_to_the_model_that_made_them_and_to_no_other(store, model):
    def plan(messages):
        if len(model.requests) == 3:
            model.broken["best"] = (503, {"error": {"message": "high demand"}})
        return leave_everything(messages)

    model.plan = plan
    checks.check()

    def signatures(request):
        return {
            c["extra_content"]["google"]["thought_signature"]
            for m in request["messages"]
            for c in m.get("tool_calls", [])
        }

    assert signatures(model.requests[1]) == {"signed by best"}
    switched = next(r for r in model.requests if r["model"] == "backup")
    assert signatures(switched) == {"skip_thought_signature_validator"}


# --- What it may and may not do -------------------------------------------------------------------


def test_the_buying_limit_holds_whatever_it_wants(toolbox):
    for a in toolbox.products.values():
        if a.order:
            toolbox.tested.add(a.sku)
            use(toolbox, "suggest_order", sku=a.sku, quantity=a.order.quantity, **words())
    assert 0 <= toolbox.left_to_spend() < config.BUYING_LIMIT_CENTS / 4


def test_refusals_explain_themselves(toolbox):
    for a in toolbox.products.values():
        toolbox.tested.add(a.sku)
    mouse = product(toolbox, "Wireless Mouse")
    use(toolbox, "suggest_order", sku=mouse.sku, quantity=940, **words())
    text, kind = use(toolbox, "suggest_order", sku=product(toolbox, "Yoga Mat, 6 mm").sku, quantity=1200, **words())
    assert kind == "refused" and "left" in text


def test_a_big_order_must_be_tested_against_weaker_demand_first(toolbox):
    mouse = product(toolbox, "Wireless Mouse")
    text, kind = use(toolbox, "suggest_order", sku=mouse.sku, quantity=940, **words())
    assert kind == "refused" and "test_plan" in text
    use(toolbox, "test_plan", sku=mouse.sku, order_quantity=940, demand_change_percent=-30)
    assert use(toolbox, "suggest_order", sku=mouse.sku, quantity=940, **words())[1] == "tool"


def test_orders_are_neither_tiny_nor_endless_and_come_in_full_packs(toolbox):
    candles = product(toolbox, "Scented Candle Trio")
    assert "too little" in use(toolbox, "suggest_order", sku=candles.sku, quantity=10, **words())[0]
    assert "days of stock" in use(toolbox, "suggest_order", sku=candles.sku, quantity=1500, **words())[0]
    use(toolbox, "suggest_order", sku=candles.sku, quantity=200, **words())
    assert candles.order.quantity % candles.pack_size == 0 and 200 <= candles.order.quantity < 218


def test_prices_stay_above_the_margin_and_must_pay_off(toolbox):
    mat, bell = product(toolbox, "Felt Desk Mat"), product(toolbox, "Kettlebell, 12 kg")
    assert "margin" in use(toolbox, "suggest_price", sku=mat.sku, price=12, **words())[0]
    assert "price war" in use(toolbox, "suggest_price", sku=mat.sku, price=20, **words())[0]
    assert "only lowers" in use(toolbox, "suggest_price", sku=mat.sku, price=40, **words())[0]
    assert "Leave the price alone" in use(toolbox, "suggest_price", sku=bell.sku, price=39.99, **words())[0]
    assert use(toolbox, "suggest_price", sku=mat.sku, price=23.99, **words())[1] == "tool"


def test_it_cannot_quote_a_number_nobody_gave_it(toolbox):
    mat = product(toolbox, "Felt Desk Mat")
    use(toolbox, "inspect_product", sku=mat.sku)
    made_up = words(reason="You sold 777 of these last month.")
    assert "777" in use(toolbox, "suggest_price", sku=mat.sku, price=23.99, **made_up)[0]
    real = words(reason=f"You have {mat.stock} left and charge $28.99.")
    assert use(toolbox, "suggest_price", sku=mat.sku, price=23.99, **real)[1] == "tool"


def test_it_cannot_say_a_late_delivery_is_in_time(toolbox):
    candles = product(toolbox, "Scented Candle Trio")
    assert candles.order.days_empty > 0
    wrong = words(reason="This arrives just in time.")
    assert "sold out for about" in use(toolbox, "suggest_order", sku=candles.sku, quantity=252, **wrong)[0]


@pytest.mark.parametrize(
    ("summary", "false_claim"),
    [
        ("Placed orders for candles.", True),
        ("I have also adjusted prices.", True),
        ("Wireless mice are ordered.", True),
        ("Reviewed the stock. Approved several urgent orders.", True),
        ("Approve the mouse order first, because it sells out on Saturday.", False),
        ("I suggest lowering the mat price, because Dealhopper cut theirs.", False),
    ],
)
def test_it_cannot_claim_to_have_done_what_it_only_suggested(summary, false_claim):
    assert bool(CLAIMS_IT_IS_DONE.search(summary)) is false_claim


def test_it_must_decide_on_everything_and_look_twice_before_finishing(toolbox):
    assert "still need a decision" in use(toolbox, "finish", summary="Done.")[0]
    for a in toolbox.undecided():
        use(toolbox, "no_change_today", sku=a.sku, **words())
    assert "Wireless Mouse gets nothing today" in use(toolbox, "finish", summary="All quiet.")[0]
    assert use(toolbox, "finish", summary="All quiet.")[1] == "tool"  # the second time it is the agent's call


def test_putting_off_something_urgent_always_shows_the_cost(toolbox):
    mouse = product(toolbox, "Wireless Mouse")
    use(toolbox, "no_change_today", sku=mouse.sku, **words(reason="There is plenty of stock."))
    assert "lost profit" in toolbox.decisions[mouse.sku].caution


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("fly_to_the_moon", "{}"),
        ("inspect_product", '{"sku": "NOPE-1"}'),
        ("test_plan", "not json"),
        ("suggest_order", "{}"),
    ],
)
def test_nonsense_gets_an_answer_instead_of_a_crash(toolbox, name, arguments):
    text, step = toolbox.use(name, arguments)
    assert text.startswith("Refused:") and step.kind == "refused"


def test_testing_an_idea_changes_nothing(toolbox):
    before = {a.sku: (a.stock, a.price_cents, a.order) for a in toolbox.products.values()}
    use(toolbox, "test_plan", sku="ELE-01", order_quantity=600, price=20, demand_change_percent=-50)
    assert before == {a.sku: (a.stock, a.price_cents, a.order) for a in toolbox.products.values()}
    assert toolbox.decisions == {}


# --- Talking to it, and what it remembers ---------------------------------------------------------


def suggest_mouse(quantity):
    return [
        ("test_plan", {"sku": "ELE-01", "order_quantity": quantity, "demand_change_percent": -30}),
        ("suggest_order", {"sku": "ELE-01", "quantity": quantity, **words()}),
    ]


def test_the_owner_can_talk_it_into_a_smaller_order(store, model):
    model.plan = leave_everything
    checks.check()
    turns = iter([suggest_mouse(400), "I made it 400."])
    model.plan = lambda messages: next(turns)
    checks.ask("That jump was a one-off.", 39)
    assert query("SELECT quantity FROM purchase_orders WHERE status = 'pending' AND product_id = 39") == [
        {"quantity": 400}
    ]
    said = query("SELECT kind, title FROM steps WHERE product_id = 39 ORDER BY id")
    assert said[-1] == {"kind": "agent", "title": "I made it 400."}
    assert {"kind": "owner", "title": "That jump was a one-off."} in said
    assert "one-off" in model.requests[-1]["messages"][-4]["content"]  # it saw what was said, after its own morning


def test_it_is_told_when_its_words_do_not_match_what_happened(store, model):
    model.plan = leave_everything
    checks.check()
    turns = iter(
        [
            [("suggest_order", {"sku": "ELE-01", "quantity": 400, **words()})],
            "Done, it is 400 now.",
            "Sorry, nothing changed.",
        ]
    )
    model.plan = lambda messages: next(turns)
    checks.ask("Make it 400.", 39)
    assert "Nothing changed for Wireless Mouse" in model.requests[-1]["messages"][-1]["content"]
    assert query("SELECT title FROM steps ORDER BY id DESC LIMIT 1")[0]["title"] == "Sorry, nothing changed."


def test_what_the_owner_approved_cannot_be_changed(store, model):
    checks.check()  # by the rules, because the conversation starts later
    order = query("SELECT * FROM purchase_orders WHERE status = 'pending' AND product_id = 39")[0]
    with db.writing() as conn:
        approvals.decide_order(conn, order["id"], True)
    change('UPDATE checks SET conversation = \'[{"role": "system", "content": ""}]\'')
    turns = iter([suggest_mouse(400), "It is already approved.", "It is already approved."])
    model.plan = lambda messages: next(turns)
    checks.ask("Make it 400.", 39)
    assert query("SELECT status, quantity FROM purchase_orders WHERE id = ?", order["id"])[0]["status"] == "approved"
    assert query("SELECT * FROM purchase_orders WHERE status = 'pending' AND product_id = 39") == []


def test_in_a_conversation_it_knows_what_was_already_approved_and_turned_down(store, model):
    checks.check()
    change('UPDATE checks SET conversation = \'[{"role": "system", "content": ""}]\'')
    first, second = query("SELECT * FROM purchase_orders WHERE status = 'pending' ORDER BY id LIMIT 2")
    with db.writing() as conn:
        approvals.decide_order(conn, first["id"], True)
        approvals.decide_order(conn, second["id"], False)
    model.plan = lambda messages: "Look at the rest."
    checks.ask("What should I look at first?", None)
    told = model.requests[-1]["messages"][-1]["content"]
    names = {p["id"]: p["name"] for p in query("SELECT id, name FROM products")}
    counted = query(
        "SELECT quantity * unit_cost_cents AS cents FROM purchase_orders WHERE status = 'pending' OR id = ?",
        first["id"],
    )
    left = config.BUYING_LIMIT_CENTS - sum(o["cents"] for o in counted)
    assert f"Once all of these are approved, {rules.money(left)} of the limit is still left" in told
    assert f"{names[first['product_id']]}: the owner approved an order" in told
    assert f"{names[second['product_id']]}: the owner turned down an order" in told


def test_a_reason_for_rejecting_is_remembered_the_next_morning(store, model):
    model.plan = leave_everything
    checks.check()
    turns = iter([suggest_mouse(400), "Done."])
    model.plan = lambda messages: next(turns)
    checks.ask("Order 400.", 39)
    order = query("SELECT * FROM purchase_orders WHERE status = 'pending'")[0]
    with db.writing() as conn:
        approvals.decide_order(conn, order["id"], False, "we are switching suppliers")

    model.plan = leave_everything
    checks.next_day()
    scan = json.loads(results(model.requests[-1]["messages"])[0])
    assert any("switching suppliers" in note for note in scan["notes_from_earlier_days"])


def test_it_can_make_its_own_notes(store, model):
    model.plan = leave_everything
    checks.check()
    turns = iter([[("save_note", {"text": "Plush bears are being dropped.", "sku": "toy-05"})], "Noted."])
    model.plan = lambda messages: next(turns)
    checks.ask("We are dropping the plush bear.", None)
    note = query("SELECT n.source, n.text, p.name FROM notes n JOIN products p ON p.id = n.product_id")[0]
    assert note == {"source": "agent", "text": "Plush bears are being dropped.", "name": "Plush Bear"}


def test_it_is_connected_only_with_a_key(monkeypatch):
    assert not agent.is_connected()
    monkeypatch.setattr(config, "AGENT_API_KEY", "x")
    assert agent.is_connected()
