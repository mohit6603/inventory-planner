"""Asks Claude to make the call on the products that need one, and to explain it to the store owner.

Claude picks between options the planner has already worked out. It never supplies a quantity, a price or a
date, and every answer is checked against what was on offer. Whatever goes wrong (no credentials, no network,
a refusal, an answer that does not fit), the built-in rules take over and the check still finishes.
"""

import json
import logging
from collections.abc import Callable
from datetime import date
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

from . import rules
from .config import CLAUDE_EFFORT, CLAUDE_MODEL
from .planner import Assessment
from .rules import Decision

log = logging.getLogger("planner.claude")

INSTRUCTIONS = """\
You are the inventory and pricing analyst for a small online store. Every morning the store's software checks \
all products, forecasts their sales and works out what could be done about each one. You get the products that \
need attention. Choose what to do with each, and explain it to the store owner, who approves or rejects it.

Choosing
- Pick one action from the product's `options`. The quantities, prices and dates in there are final.
- Running out of something that sells is usually the most expensive mistake. Lowering the price of something \
that is about to sell out only empties the shelf sooner.
- A price cut has to earn its place. Weigh the estimated extra profit against the margin given up, and look at \
whether sales here have really suffered. When the gain is small or the evidence thin, doing nothing is a good \
answer.
- `forecast_check` shows what the forecast would have said two weeks ago next to what really sold. Where the two \
are far apart, trust the forecast less and tell the owner.

Writing, for an owner who reads this on a phone between other jobs
- headline: what to do and why, in under 70 characters. For example: "Order 144 now: sells out Tuesday".
- explanation: two or three plain sentences with the numbers that decided it. Use only numbers from the data. \
Say "you". Avoid trade terms such as reorder point, safety stock, SKU or elasticity.
- caution: one sentence on what could make this the wrong call, or an empty string if nothing stands out.
- summary: two or three sentences to open the owner's day. Say what needs them first, and why."""


class Choice(BaseModel):
    sku: str
    action: Literal["do_nothing", "lower_price", "reorder"]
    headline: str
    explanation: str
    caution: str = Field(description="Empty string if nothing stands out")


class Briefing(BaseModel):
    """One entry in `decisions` for every product in the data."""

    decisions: list[Choice]
    summary: str


class Unavailable(Exception):
    """Claude could not decide. The message is written for the dashboard."""


def is_connected() -> bool:
    """True when the SDK finds credentials: an API key, or a sign-in made with `ant auth login`."""
    client = anthropic.Anthropic()
    return any((client.api_key, client.auth_token, client.credentials))


def decide(
    flagged: list[Assessment], today: date, on_progress: Callable[[int], None]
) -> tuple[list[Decision], str, str]:
    """Returns the decisions, the summary and the name of the model that wrote them."""
    message = _ask({"today": rules.day(today.isoformat()), "products": [_brief(a) for a in flagged]}, on_progress)
    briefing = message.parsed_output
    if message.stop_reason == "refusal" or briefing is None:
        raise Unavailable("Claude did not give a usable answer")

    answers = {choice.sku: choice for choice in briefing.decisions}
    decisions = []
    for a in flagged:
        choice = answers.get(a.sku)
        if choice is None or choice.action not in _options(a):
            log.warning("No usable choice for %s, using the built-in rules", a.sku)
            decisions.append(rules.decide(a))
            continue
        decisions.append(
            Decision(
                a.product_id,
                choice.action,
                choice.headline.strip(),
                choice.explanation.strip(),
                choice.caution.strip() or None,
                decided_by="claude",
            )
        )
    return decisions, briefing.summary.strip(), message.model


def _ask(data: dict, on_progress: Callable[[int], None]):
    try:
        client = anthropic.Anthropic(timeout=120, max_retries=1)
        written = ""
        with client.beta.messages.stream(
            model=CLAUDE_MODEL,
            max_tokens=32_000,
            output_config={"effort": CLAUDE_EFFORT},
            output_format=Briefing,
            system=INSTRUCTIONS,
            messages=[{"role": "user", "content": json.dumps(data, indent=1)}],
            # If a safety filter declines by mistake, the API retries on another Claude model by itself.
            fallbacks="default",
            betas=["server-side-fallback-2026-07-01"],
        ) as stream:
            for text in stream.text_stream:
                written += text
                on_progress(written.count('"sku"'))
            message = stream.get_final_message()
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
        log.warning("Claude rejected the credentials: %s", error)
        raise Unavailable("the Claude API key was not accepted") from error
    except anthropic.RateLimitError as error:
        raise Unavailable("Claude's rate limit was reached") from error
    except anthropic.APIStatusError as error:
        log.warning("Claude returned an error: %s", error)
        raise Unavailable("Claude returned an error") from error
    except anthropic.APIConnectionError as error:
        raise Unavailable("Claude could not be reached") from error
    except anthropic.AnthropicError as error:
        log.warning("Claude could not be used: %s", error)
        raise Unavailable("Claude could not be used") from error
    except ValueError as error:  # cut off or malformed, so it does not fit the Briefing shape
        log.warning("Claude's answer could not be read: %s", error)
        raise Unavailable("Claude did not give a usable answer") from error
    log.info("Claude used %d input and %d output tokens", message.usage.input_tokens, message.usage.output_tokens)
    return message


# --- What Claude sees -----------------------------------------------------------------------------


def _options(a: Assessment) -> dict:
    options: dict[str, object] = {"do_nothing": "Leave stock and price as they are."}
    if a.order:
        options["reorder"] = {
            "quantity": a.order.quantity,
            "total_cost": _dollars(a.order.total_cents),
            "arrives": rules.day(a.order.arrives),
            "days_sold_out_before_it_arrives": a.order.days_empty,
            "stock_left_when_it_arrives": a.order.left_at_delivery,
            "profit_lost_without_it": round(a.order.worth_cents / 100),
        }
    if a.price_match and a.price_match.gain_cents > 0:
        options["lower_price"] = {
            "new_price": _dollars(a.price_match.price_cents),
            "profit_next_two_weeks_at_new_price": round(a.price_match.profit_if_matched_cents / 100),
            "profit_next_two_weeks_at_current_price": round(a.price_match.profit_if_held_cents / 100),
            "note": "Temporary. The current price returns once no competitor is cheaper.",
        }
    return options


def _brief(a: Assessment) -> dict:
    brief = {
        "sku": a.sku,
        "product": a.name,
        "in_stock": a.stock,
        "already_on_order": f"{a.on_order}, next delivery {rules.day(a.next_delivery)}" if a.on_order else 0,
        "stock_runs_out": rules.day(a.runs_out_on) if a.runs_out_on else "not in the next month",
        "supplier": f"{a.supplier}, delivers in {a.lead_days} days",
        "forecast_next_two_weeks": a.next_14_days,
        "forecast_check": {"predicted_for_last_two_weeks": a.tested_predicted, "really_sold": a.tested_sold},
        "our_price": _dollars(a.price_cents),
        "unit_cost": _dollars(a.cost_cents),
        "competitor_prices": {name: _dollars(cents) for name, cents in a.competitors.items()},
    }
    if cut := a.undercut:
        brief["undercut"] = {
            "cheapest": cut.competitor,
            "we_are_dearer_by": f"{cut.gap:.0%}",
            "since": rules.day(cut.since),
            "sold_since": cut.sold,
            "normally_would_have_sold": cut.expected,
        }
        reason = {
            "margin": f"would go below {_dollars(cut.floor_cents)}, the lowest price that keeps the minimum margin",
            "profit": "would earn less over the next two weeks than keeping the current price",
            "snoozed": "the owner turned this down in the last few days",
        }.get(cut.why_not_match)
        if reason:
            brief["undercut"]["why_matching_is_not_an_option"] = reason
    if a.order_snoozed:
        brief["why_ordering_is_not_an_option"] = "the owner turned this down in the last few days"
    brief["options"] = _options(a)
    return brief


def _dollars(cents: int) -> float:
    return cents / 100
