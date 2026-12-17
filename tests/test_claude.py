"""The Claude path, run through the real SDK against a local stand-in for the API."""

import json

from conftest import query

from app import checks


def agree(products):
    """Answer like a sensible analyst: take the first real option each product offers."""
    return {
        "decisions": [
            {
                "sku": p["sku"],
                "action": next((name for name in ("reorder", "lower_price") if name in p["options"]), "do_nothing"),
                "headline": f"Claude on {p['product']}",
                "explanation": "Because the numbers say so.",
                "caution": "",
            }
            for p in products
        ],
        "summary": "Start with the mouse.",
    }


def latest_check():
    return query("SELECT * FROM checks ORDER BY id DESC LIMIT 1")[0]


def test_claude_decides_and_explains(store, fake_claude):
    fake_claude.answer = agree
    checks.check()
    check = latest_check()
    assert (check["decided_by"], check["model"], check["summary"]) == (
        "claude",
        "claude-opus-5-5",
        "Start with the mouse.",
    )
    written = query("SELECT * FROM decisions WHERE decided_by = 'claude'")
    assert len(written) == check["products_flagged"]
    assert all(d["headline"].startswith("Claude on") and d["caution"] is None for d in written)


def test_the_request_is_shaped_the_way_the_api_expects(store, fake_claude):
    fake_claude.answer = agree
    checks.check()
    (request,) = fake_claude.requests
    body = request["body"]
    assert body["model"] == "claude-opus-5-5" and body["stream"] is True
    assert body["output_config"]["effort"] == "medium"
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in request["headers"]["anthropic-beta"]
    schema = body["output_config"]["format"]["schema"]
    assert schema["additionalProperties"] is False and schema["required"] == ["decisions", "summary"]
    assert not {"temperature", "top_p", "top_k", "thinking"} & body.keys()  # rejected by this model


def test_only_products_that_need_attention_are_sent_and_no_numbers_can_come_back(store, fake_claude):
    fake_claude.answer = agree
    checks.check()
    body = fake_claude.requests[0]["body"]
    products = json.loads(body["messages"][0]["content"])["products"]
    assert len(products) == latest_check()["products_flagged"] < 30
    assert all("do_nothing" in p["options"] for p in products)
    fields = body["output_config"]["format"]["schema"]["$defs"]["Choice"]["properties"]
    assert set(fields) == {"sku", "action", "headline", "explanation", "caution"}
    assert fields["action"]["enum"] == ["do_nothing", "lower_price", "reorder"]


def test_an_action_that_was_not_on_offer_is_replaced_by_the_rules(store, fake_claude):
    def overreach(products):
        answer = agree(products)
        for choice, product in zip(answer["decisions"], products, strict=True):
            if "lower_price" not in product["options"]:
                choice["action"] = "lower_price"
        return answer

    fake_claude.answer = overreach
    checks.check()
    allowed = {d["product_id"] for d in query("SELECT * FROM decisions WHERE action = 'lower_price'")}
    assert allowed == {d["product_id"] for d in query("SELECT * FROM decisions WHERE rules_action = 'lower_price'")}


def test_a_product_claude_forgot_is_decided_by_the_rules(store, fake_claude):
    def forgetful(products):
        return agree(products[1:])

    fake_claude.answer = forgetful
    checks.check()
    by_claude = query("SELECT COUNT(*) AS n FROM decisions WHERE decided_by = 'claude'")[0]["n"]
    assert by_claude == latest_check()["products_flagged"] - 1
    assert len(query("SELECT * FROM decisions WHERE check_id = (SELECT MAX(id) FROM checks)")) == 100


def test_when_claude_holds_back_nothing_is_drafted(store, fake_claude):
    def cautious(products):
        answer = agree(products)
        for choice in answer["decisions"]:
            choice["action"] = "do_nothing"
        return answer

    fake_claude.answer = cautious
    checks.check()
    assert query("SELECT * FROM purchase_orders WHERE status = 'pending'") == []
    disagreed = query("SELECT * FROM decisions WHERE action != rules_action")
    assert disagreed  # the dashboard shows what the rules would have done


def finishes_with_the_rules(note):
    check = latest_check()
    assert check["decided_by"] == "rules"
    assert note in check["note"]
    assert query("SELECT * FROM purchase_orders WHERE status = 'pending'")


def test_outages_fall_back_to_the_rules(store, fake_claude, monkeypatch):
    monkeypatch.setattr("anthropic._base_client.BaseClient._calculate_retry_timeout", lambda *a, **k: 0)
    for status, note in (
        (401, "not accepted"),
        (429, "rate limit"),
        (500, "returned an error"),
        (529, "returned an error"),
    ):
        fake_claude.status = status
        checks.check()
        finishes_with_the_rules(note)


def test_no_connection_falls_back_to_the_rules(store, fake_claude, monkeypatch):
    monkeypatch.setattr("anthropic._base_client.BaseClient._calculate_retry_timeout", lambda *a, **k: 0)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")
    checks.check()
    finishes_with_the_rules("could not be reached")


def test_a_refusal_falls_back_to_the_rules(store, fake_claude):
    fake_claude.stop_reason = "refusal"
    checks.check()
    finishes_with_the_rules("usable answer")


def test_a_cut_off_answer_falls_back_to_the_rules(store, fake_claude):
    fake_claude.stop_reason = "max_tokens"
    fake_claude.answer = lambda products: "not the shape we asked for"
    checks.check()
    finishes_with_the_rules("usable answer")
