"""The built-in decision rules, and plain-English reasons for them.

They decide whenever the agent is not available, and whatever it leaves open. They always take the recommended order.
"""

from dataclasses import dataclass
from datetime import date

from .config import MIN_MARGIN, SNOOZE_DAYS, UNDERCUT_GAP
from .planner import Assessment


@dataclass
class Decision:
    product_id: int
    action: str  # 'do_nothing', 'lower_price' or 'reorder'
    headline: str
    explanation: str
    caution: str | None
    decided_by: str = "rules"


def choose(a: Assessment) -> str:
    """Running out comes first. A lower price only makes sense when there is stock to sell at it."""
    if a.order:
        return "reorder"
    if a.price_match and a.price_match.gain_cents > 0:
        return "lower_price"
    return "do_nothing"


def decide_all(assessments: list[Assessment], left_to_spend: int) -> list[Decision]:
    """Decide on every product. When money is short, the orders that cannot wait until tomorrow go first."""
    decisions = {}
    orders = [a for a in assessments if choose(a) == "reorder"]
    for a in sorted(orders, key=lambda a: (-a.order.waiting_cents, -a.order.worth_cents)):
        if a.order.total_cents <= left_to_spend:
            left_to_spend -= a.order.total_cents
        else:
            decisions[a.product_id] = Decision(a.product_id, "do_nothing", *_why_wait(a))
    return [decisions.get(a.product_id) or decide(a) for a in assessments]


def decide(a: Assessment) -> Decision:
    action = choose(a)
    headline, explanation, caution = {
        "reorder": _why_reorder,
        "lower_price": _why_lower_price,
        "do_nothing": _why_do_nothing,
    }[action](a)
    return Decision(a.product_id, action, headline, explanation, caution)


def summarize(assessments: list[Assessment], decisions: list[Decision]) -> str:
    """The opening line of the day: how much is waiting, and what to look at first."""
    by_id = {a.product_id: a for a in assessments}
    orders = [by_id[d.product_id] for d in decisions if d.action == "reorder"]
    cuts = [d for d in decisions if d.action == "lower_price"]
    if not orders and not cuts:
        return "Nothing needs your approval today. Stock is healthy and no price needs to move."
    waiting = " and ".join(part for part in (_count(len(orders), "order"), _count(len(cuts), "price cut")) if part)
    text = f"{waiting} {'is' if len(orders) + len(cuts) == 1 else 'are'} waiting for you."
    urgent = sorted((a for a in orders if a.order.days_empty), key=lambda a: -a.order.worth_cents)
    if urgent:
        names = [a.name for a in urgent[:2]]
        text += f" Start with {' and '.join(names)}: waiting costs the most there."
    if orders:
        text += f" All orders together come to {estimate(sum(a.order.total_cents for a in orders))}."
    return text


# --- Reasons --------------------------------------------------------------------------------------


def _why_reorder(a: Assessment):
    order = a.order
    if a.stock == 0:
        headline = f"Order {order.quantity} now: already sold out"
    elif order.days_empty:
        headline = f"Order {order.quantity} now: sells out {day(a.runs_out_on)}"
    else:
        headline = f"Order {order.quantity} to stay in stock"

    have = f"You have {a.stock} left" if a.stock else "The shelf is empty"
    if a.on_order:
        have += f" and {a.on_order} on the way"
    text = f"{have}, and the forecast is {a.next_14_days} sales over the next two weeks. "
    text += f"{a.supplier} takes {a.lead_days} days, so an order placed today lands on {day(order.arrives)}"
    if order.days_empty:
        text += f", after about {_count(order.days_empty, 'day')} with nothing to sell."
    else:
        text += f", when about {order.left_at_delivery} should be left."
    text += f" {order.quantity} covers the wait plus two weeks of sales."
    if a.undercut:
        text += f" {a.undercut.competitor} is cheaper, but a lower price now would only empty the shelf sooner."
    return headline, text, _forecast_warning(a)


def _why_wait(a: Assessment):
    headline = "Wait with this order: today's buying limit is used up"
    text = (
        f"An order of {a.order.quantity} would cost {estimate(a.order.total_cents)}. Today's limit went to products "
        f"where waiting costs you more. You have {a.stock} left, and it will come up again tomorrow."
    )
    return headline, text, cost_of_waiting(a)


def cost_of_waiting(a: Assessment) -> str | None:
    """The plain fact about putting an order off, so nobody has to take the agent's word for it."""
    if not a.order or a.order.waiting_cents < 100:
        return None
    return (
        f"It should sell out around {day(a.runs_out_on)} and a delivery takes {a.lead_days} days, so waiting until "
        f"tomorrow costs about {estimate(a.order.waiting_cents)} in lost profit."
    )


def _why_lower_price(a: Assessment):
    cut, match = a.undercut, a.price_match
    exact = match.price_cents == cut.price_cents
    headline = (
        f"Match {cut.competitor} at {money(match.price_cents)}"
        if exact
        else f"Drop to {money(match.price_cents)}, close to {cut.competitor}"
    )
    text = f"{cut.competitor} sells this for {money(cut.price_cents)} and you charge {money(a.price_cents)}. "
    if cut.days >= 3 and cut.sold < cut.expected:
        text += f"Since {day(cut.since)} you have sold {cut.sold} where {cut.expected} would be normal. "
    else:
        text += "It is too early to see the effect here, but past undercuts like this have cost you sales. "
    text += (
        f"At the new price you still make {money(match.price_cents - a.cost_cents)} on each one, and should earn "
        f"about {estimate(match.gain_cents)} more over the next two weeks than by holding."
    )
    return headline, text, "This assumes shoppers come back once the price matches."


def _why_do_nothing(a: Assessment):
    cut = a.undercut
    if a.is_low and a.order_snoozed:
        headline = "No order: you turned this down recently"
        text = (
            f"Stock is low ({a.stock} left, {a.next_14_days} expected to sell in two weeks), but you rejected an "
            f"order in the last {SNOOZE_DAYS} days. It will come up again after that."
        )
        return headline, text, None
    if a.is_waiting:
        headline = f"Delivery on the way, with a gap before {day(a.next_delivery)}"
        text = (
            f"{a.on_order} are due from {a.supplier} on {day(a.next_delivery)}, but stock should run out on "
            f"{day(a.runs_out_on)}. An order placed today would land even later, so there is nothing more to do."
        )
        return headline, text, None
    if cut and cut.why_not_match == "margin":
        headline = f"Hold at {money(a.price_cents)}: matching would sell too close to cost"
        text = (
            f"{cut.competitor} sells this for {money(cut.price_cents)}. It costs you {money(a.cost_cents)}, so "
            f"anything under {money(cut.floor_cents)} would leave less than your {MIN_MARGIN:.0%} minimum margin."
        )
        return headline, text, "Expect slower sales until their price goes back up."
    if cut and cut.why_not_match == "profit":
        match = a.price_match
        headline = f"Hold at {money(a.price_cents)}: matching would earn less"
        text = (
            f"{cut.competitor} sells this for {money(cut.price_cents)}. Matching would win sales back but "
            f"earn about {estimate(match.profit_if_matched_cents)} over two weeks, against "
            f"{estimate(match.profit_if_held_cents)} at today's price."
        )
        return headline, text, None
    if cut:
        headline = f"Hold at {money(a.price_cents)}: you turned a price cut down recently"
        text = f"{cut.competitor} is still cheaper at {money(cut.price_cents)}. This will come up again in a few days."
        return headline, text, None
    cover = f"lasts until about {day(a.runs_out_on)}" if a.runs_out_on else "lasts more than a month"
    text = f"Stock {cover} and no competitor is more than {UNDERCUT_GAP:.0%} cheaper."
    return "Nothing to do", text, None


def _forecast_warning(a: Assessment) -> str | None:
    """Own up when the model recently got this product wrong."""
    if a.tested_sold >= 20 and abs(a.tested_predicted - a.tested_sold) > 0.3 * a.tested_sold:
        return (
            f"The forecast is shaky for this one: over the last two weeks it would have said {a.tested_predicted}, "
            f"and {a.tested_sold} sold."
        )
    return None


# --- Wording --------------------------------------------------------------------------------------


def money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def estimate(cents: int) -> str:
    """Cents on a guess would suggest precision it does not have."""
    return f"${cents / 100:,.0f}"


def day(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%a} {d.day} {d:%b}"


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}" if n else ""
