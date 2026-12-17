"""The agent's hands. It can look, test ideas and make suggestions, and nothing else.

Every rule that protects the owner's money is enforced here, in code, whatever the model says. A tool that refuses
explains why, so the agent can change its plan. Nothing in this file orders anything or changes a price: a
suggestion only ends up in front of the owner.
"""

import json
import math
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import NamedTuple

import numpy as np
from pydantic import BaseModel, Field, ValidationError

from . import planner
from .config import BIG_ORDER_CENTS, BUYING_LIMIT_CENTS, HISTORY_DAYS, MAX_COVER_DAYS, MIN_MARGIN, MIN_ORDER_DAYS
from .planner import Assessment, StoreView
from .rules import Decision, cost_of_waiting, day, estimate, money

TEST_DAYS = 35

# "I ordered", "Prices were lowered", "... and adjusted": the agent only suggests, so none of that is true.
DONE = "(placed|ordered|approved|secured|lowered|adjusted|reduced|changed|matched)"
CLAIMS_IT_IS_DONE = re.compile(
    rf"(^|[.!;,] |\band |\bi |\bwe |\b(have|has|had|is|are|was|were|been) )(also |now )?{DONE}\b", re.I
)


class Refused(Exception):
    """The agent asked for something that is not allowed or makes no sense. The message goes back to it."""


@dataclass
class Step:
    """One thing the agent did, worded for people."""

    kind: str  # 'tool', 'refused', 'agent' or 'owner'
    title: str
    detail: str | None = None
    tool: str | None = None
    product_id: int | None = None


# --- What each tool needs -------------------------------------------------------------------------


class Nothing(BaseModel):
    pass


class Product(BaseModel):
    sku: str = Field(description="The product's code, for example ELE-01")


class Plan(Product):
    order_quantity: int = Field(0, ge=0, description="Units to order today. 0 tests not ordering.")
    price: float | None = Field(None, gt=0, description="A new price in dollars. Leave out to keep today's price.")
    demand_change_percent: float = Field(
        0, ge=-90, le=300, description="How far demand turns out from the forecast: -30 means 30% lower."
    )


class Wording(Product):
    headline: str = Field(description="What to do and why, under 70 characters")
    reason: str = Field(description="Two or three plain sentences for the owner, with the numbers that decided it")


class OrderIdea(Wording):
    quantity: int = Field(gt=0, description="Units to order. Rounded up to full packs.")
    caution: str = Field("", description="One sentence on what could make this wrong. Empty if nothing stands out.")


class PriceIdea(Wording):
    price: float = Field(gt=0, description="The new price in dollars")
    caution: str = Field("", description="One sentence on what could make this wrong. Empty if nothing stands out.")


class Note(BaseModel):
    text: str = Field(description="One sentence worth knowing on other days", max_length=300)
    sku: str | None = Field(None, description="The product it is about, if any")


class Summary(BaseModel):
    summary: str = Field(description="Two short sentences, under 40 words: what needs the owner first today, and why")


class Tool(NamedTuple):
    description: str
    needs: type[BaseModel]
    run: Callable


@dataclass
class Toolbox:
    """One morning's worth of facts, and the suggestions made so far."""

    view: StoreView
    notes: list[dict] = field(default_factory=list)  # {"day", "source", "sku", "text"}
    spent_cents: int = 0  # already approved today
    settled: dict[str, str] = field(default_factory=dict)  # {sku: why it can no longer be changed}
    kept_cents: dict[str, int] = field(default_factory=dict)  # earlier suggestions still waiting: {sku: cost}
    decisions: dict[str, Decision] = field(default_factory=dict)
    new_notes: list[Note] = field(default_factory=list)
    background: str = ""  # what was said before, when this is a conversation
    seen: dict[str, str] = field(default_factory=dict)  # everything the tools said about each product
    failed: dict[str, str] = field(default_factory=dict)  # suggestions that were refused and not put right: {sku: why}
    tested: set[str] = field(default_factory=set)  # products whose order was tried against weaker demand
    reviewed: bool = False
    summary: str | None = None

    def __post_init__(self):
        self.products = {a.sku: a for a in self.view.assessments}
        self.recommended = {a.sku: a.order for a in self.view.assessments if a.order}

    # --- Entry points -----------------------------------------------------------------------------

    @staticmethod
    def schemas() -> list[dict]:
        """The tools, described the way the model expects them."""
        result = []
        for name, tool in TOOLS.items():
            schema = tool.needs.model_json_schema()
            parameters = {
                "type": "object",
                "properties": schema.get("properties", {}),
                "required": schema.get("required", []),
            }
            result.append(
                {
                    "type": "function",
                    "function": {"name": name, "description": tool.description, "parameters": parameters},
                }
            )
        return result

    def use(self, name: str, arguments: str) -> tuple[str, Step]:
        """Run a tool. Returns the answer for the agent, and a line for the people watching."""
        try:
            if name not in TOOLS:
                raise Refused(f"There is no tool called {name}. You have: {', '.join(TOOLS)}.")
            try:
                request = TOOLS[name].needs.model_validate_json(arguments or "{}")
            except ValidationError as error:
                first = error.errors()[0]
                raise Refused(f"{'.'.join(map(str, first['loc'])) or 'input'}: {first['msg']}") from error
            answer, step = TOOLS[name].run(self, request)
            text = answer if isinstance(answer, str) else json.dumps(answer, separators=(",", ":"))
            if sku := getattr(request, "sku", None):
                self._remember(sku.strip().upper(), f"{arguments} {text}")
            step.tool, step.detail = name, text
            if name in ("suggest_order", "suggest_price", "no_change_today"):
                self.failed.pop(request.sku.strip().upper(), None)
            return text, step
        except Refused as refusal:
            text = f"Refused: {refusal}"
            if name.startswith("suggest") and (product_id := self._product_id(arguments)):
                self.failed[next(a.sku for a in self.view.assessments if a.product_id == product_id)] = str(refusal)
            return text, Step(
                "refused", self._attempt(name, arguments), str(refusal), name, self._product_id(arguments)
            )

    # --- Looking ----------------------------------------------------------------------------------

    def scan_store(self, _: Nothing):
        flagged = sorted(
            (a for a in self.view.assessments if a.flagged),
            key=lambda a: (-a.order.waiting_cents, -a.order.worth_cents) if a.order else (0, 0),
        )
        soon = sorted(
            (a for a in self.view.assessments if not a.flagged and a.order_due_in and a.order_due_in <= 4),
            key=lambda a: a.order_due_in,
        )
        glances = [self._glance(a) for a in flagged]
        for glance in glances:
            self._remember(glance["sku"], json.dumps(glance))
        answer = {
            "today": day(self.view.today.isoformat()),
            "buying_limit_today": estimate(BUYING_LIMIT_CENTS),
            "left_to_spend_today": estimate(self.left_to_spend()),
            "needs_a_decision": glances,
            "will_need_an_order_soon": [f"{a.sku} {a.name}, in about {a.order_due_in} days" for a in soon],
            "everything_else": f"{len(self.view.assessments) - len(flagged) - len(soon)} products look fine",
            "notes_from_earlier_days": [f"{n['day']}, {n['source']}: {n['text']}" for n in self.notes] or "none",
        }
        title = f"Scanned the store: {len(flagged)} of {len(self.view.assessments)} products need a decision"
        return answer, Step("tool", title)

    def _glance(self, a: Assessment) -> dict:
        signs = []
        if a.is_low:
            signs.append("stock is low")
        if a.is_waiting:
            signs.append("sells out before the delivery that is on its way")
        if a.undercut:
            signs.append(f"{a.undercut.competitor} is cheaper, you are {a.undercut.gap:.0%} dearer")
        if off := self._forecast_miss(a):
            signs.append(f"the forecast was recently {off}")
        glance = {"sku": a.sku, "name": a.name, "signs": signs}
        if a.order:
            glance["recommended_order"] = f"{a.order.quantity} for {estimate(a.order.total_cents)}"
            glance["waiting_until_tomorrow_costs"] = (
                estimate(a.order.waiting_cents) if a.order.waiting_cents else "nothing"
            )
        if a.undercut and not a.is_low:
            glance["matching_the_price"] = self._about_matching(a)
        if a.sku in self.settled:
            glance["already_settled"] = self.settled[a.sku]
        return glance

    @staticmethod
    def _about_matching(a: Assessment) -> str:
        if not a.price_match:
            return "not allowed, it would sell too close to cost"
        earns = f"{estimate(a.price_match.profit_if_matched_cents)} in two weeks at {money(a.price_match.price_cents)}"
        gain = a.price_match.gain_cents
        return (
            f"earns {earns}, which is {estimate(abs(gain))} {'more' if gain > 0 else 'less'} than keeping today's price"
        )

    def inspect_product(self, request: Product):
        a = self._find(request.sku)
        answer = {
            "sku": a.sku,
            "name": a.name,
            "in_stock": a.stock,
            "on_the_way": f"{a.on_order}, next delivery {day(a.next_delivery)}" if a.on_order else 0,
            "sells_out": day(a.runs_out_on) if a.runs_out_on else "not in the next five weeks",
            "supplier": f"{a.supplier}, delivers in {a.lead_days} days, packs of {a.pack_size}",
            "forecast_next_14_days": f"{a.next_14_days}, most likely {a.next_14_days_low} to {a.next_14_days_high}",
            "forecast_for_the_last_14_days": f"{a.tested_predicted}, and {a.tested_sold} really sold",
            "cost_each": money(a.cost_cents),
            "your_price": money(a.price_cents),
            "competitor_prices": {name: money(cents) for name, cents in a.competitors.items()},
            "lowest_price_allowed": money(planner.lowest_allowed_price(a.cost_cents)),
        }
        if order := a.order:
            answer["recommended_order"] = {
                "quantity": order.quantity,
                "cost": money(order.total_cents),
                "arrives": day(order.arrives),
                "days_sold_out_before_it_arrives": order.days_empty,
                "stock_left_when_it_arrives": order.left_at_delivery,
                "waiting_until_tomorrow_costs": estimate(order.waiting_cents) if order.waiting_cents else "nothing",
                "never_ordering_costs": estimate(order.worth_cents),
            }
        if cut := a.undercut:
            answer["since_the_competitor_got_cheaper"] = (
                f"{cut.sold} sold since {day(cut.since)}, where {cut.expected} would be normal"
            )
            answer["matching_the_price"] = self._about_matching(a)
        about = [n["text"] for n in self.notes if n["sku"] == a.sku]
        if about:
            answer["notes"] = about
        return answer, Step(
            "tool",
            f"Looked at {a.name}: {a.stock} left, {a.next_14_days} expected to sell in two weeks",
            product_id=a.product_id,
        )

    def sales_history(self, request: Product):
        a = self._find(request.sku)
        history = self.view.history[a.product_id]
        units, known = history.units, history.known
        weeks = [int(units[i : i + 7].sum()) for i in range(0, HISTORY_DAYS, 7)]
        start = len(units) - 21
        answer = {
            "sku": a.sku,
            "sold_per_week_oldest_first": weeks,
            "last_21_days_oldest_first": [int(n) for n in units[start:]],
            "sold_out_on": [day(history.days[i]) for i in range(len(units)) if not known[i]][-10:] or "never",
            "price_changes": history.price_changes[-8:] or "none in 18 weeks",
        }
        recent, earlier = np.mean(weeks[-2:]), np.mean(weeks[-8:-2])
        change = recent / earlier - 1 if earlier else 0
        shape = "steady" if abs(change) < 0.15 else f"{'up' if change > 0 else 'down'} {abs(change):.0%} lately"
        return answer, Step("tool", f"Read 18 weeks of sales for {a.name}: {shape}", product_id=a.product_id)

    # --- Testing ideas ----------------------------------------------------------------------------

    def test_plan(self, request: Plan):
        a = self._find(request.sku)
        outlook = self.view.outlooks[a.product_id]
        price = round(request.price * 100) if request.price else a.price_cents
        quantity = self._full_packs(a, request.order_quantity)
        factor = 1 + request.demand_change_percent / 100
        if quantity and request.demand_change_percent <= -15:
            self.tested.add(a.sku)
        plan = self._play(a, outlook.demand_at(a, price) * factor, price, quantity, outlook.arrivals)
        nothing = self._play(a, outlook.demand * factor, a.price_cents, 0, outlook.arrivals)
        answer = {
            "sku": a.sku,
            "plan": {
                "order": quantity,
                "order_cost": money(quantity * a.cost_cents),
                "price": money(price),
                "demand": f"{request.demand_change_percent:+.0f}%",
            },
            f"over_the_next_{TEST_DAYS}_days": plan,
            "doing_nothing_instead": nothing,
        }
        idea = [f"ordering {quantity}" if quantity else "", f"a price of {money(price)}" if request.price else ""]
        idea = " and ".join(part for part in idea if part) or "doing nothing"
        if request.demand_change_percent:
            direction = "higher" if request.demand_change_percent > 0 else "lower"
            idea += f" if demand is {abs(request.demand_change_percent):.0f}% {direction}"
        empty = plan["days_sold_out"]
        outcome = f"{empty} day{'' if empty == 1 else 's'} sold out" if empty else "never sells out"
        return answer, Step(
            "tool", f"Tested {idea} for {a.name}: {outcome}, {plan['left_at_the_end']} left", product_id=a.product_id
        )

    @staticmethod
    def _play(a: Assessment, demand: np.ndarray, price: int, quantity: int, arrivals: dict) -> dict:
        arrivals = {**arrivals, a.lead_days: arrivals.get(a.lead_days, 0) + quantity}
        sold, closing = planner.run_down(demand[:TEST_DAYS], a.stock, arrivals)
        return {
            "units_sold": round(sold.sum()),
            "days_sold_out": int((closing <= 0).sum()),
            "left_at_the_end": round(closing[-1]),
            "profit": estimate(round(sold.sum() * (price - a.cost_cents))),
        }

    # --- Deciding ---------------------------------------------------------------------------------

    def suggest_order(self, request: OrderIdea):
        a = self._open(request.sku)
        quantity = self._full_packs(a, request.quantity)
        order, path = planner.order_for(a, self.view.outlooks[a.product_id], self.view.today, quantity)
        if order.total_cents > (left := self.left_to_spend(apart_from=a.sku)):
            raise Refused(
                f"{quantity} × {a.name} costs {money(order.total_cents)}, but only {money(max(left, 0))} of today's "
                f"{estimate(BUYING_LIMIT_CENTS)} limit is left. Order less, let it wait, or replace another suggestion."
            )
        per_day = max(a.next_14_days / 14, 0.1)
        if quantity < (least := math.ceil(per_day * MIN_ORDER_DAYS)):
            raise Refused(f"That is too little to be worth a delivery. Order at least {least}, or let it wait.")
        cover = (a.stock + a.on_order + quantity) / per_day
        if cover > MAX_COVER_DAYS + a.lead_days:
            most = math.floor(per_day * (MAX_COVER_DAYS + a.lead_days) - a.stock - a.on_order)
            raise Refused(
                f"That is {cover:.0f} days of stock. At most {max(most, 0)} units are allowed for this product."
            )
        shaky = self._forecast_miss(a)
        if (order.total_cents >= BIG_ORDER_CENTS or shaky) and a.sku not in self.tested:
            why = f"the forecast was recently {shaky}" if shaky else f"it costs {estimate(order.total_cents)}"
            raise Refused(
                f"This one needs a closer look first, because {why}. Read its sales_history, then use test_plan with "
                "this order and demand about 30% lower, to see what happens if sales do not hold up."
            )
        self._remember(a.sku, f"{quantity} {money(order.total_cents)} {quantity // a.pack_size}")
        self._fact_check(a, f"{request.headline} {request.reason} {request.caution}", order)
        a.order, a.daily["stock_with_order"] = order, path
        self._decide(a, "reorder", request)
        answer = f"Suggested to the owner: {quantity} for {money(order.total_cents)}. "
        answer += f"{money(self.left_to_spend())} left to spend today."
        return answer, Step(
            "tool",
            f"Suggested ordering {quantity} × {a.name} for {estimate(order.total_cents)}",
            product_id=a.product_id,
        )

    def suggest_price(self, request: PriceIdea):
        a = self._open(request.sku)
        price, floor = round(request.price * 100), planner.lowest_allowed_price(a.cost_cents)
        if not a.competitors:
            raise Refused("No competitor sells this, so there is nothing to match.")
        if price >= a.price_cents:
            raise Refused(f"The price is {money(a.price_cents)} already. This tool only lowers prices.")
        if price < floor:
            raise Refused(
                f"{money(price)} is below {money(floor)}, the lowest price that keeps a {MIN_MARGIN:.0%} margin."
            )
        if price < min(a.competitors.values()):
            raise Refused(f"Matching {money(min(a.competitors.values()))} is enough. Going lower starts a price war.")
        match = planner.price_for(a, self.view.outlooks[a.product_id], price)
        if match.gain_cents <= 0:
            raise Refused(
                f"At {money(price)} it would earn {estimate(match.profit_if_matched_cents)} in two weeks, against "
                f"{estimate(match.profit_if_held_cents)} at today's price. Leave the price alone."
            )
        self._remember(a.sku, f"{estimate(match.gain_cents)} {money(price)}")
        self._fact_check(a, f"{request.headline} {request.reason} {request.caution}")
        a.price_match = match
        self._decide(a, "lower_price", request)
        answer = f"Suggested to the owner: {money(price)}. The old price returns once no competitor is cheaper."
        return answer, Step("tool", f"Suggested lowering {a.name} to {money(price)}", product_id=a.product_id)

    def no_change_today(self, request: Wording):
        a = self._open(request.sku)
        text = f"{request.headline} {request.reason}"
        self._fact_check(a, text)
        if (fact := self._cost_of_holding(a)) and re.search(r"earns? more|more profit|better|higher profit", text):
            raise Refused(f"That is not right. {fact} Suggest the lower price, or give the real reason for keeping it.")
        self._decide(a, "do_nothing", request)
        fact = cost_of_waiting(a) if a.is_low else self._cost_of_holding(a)
        self.decisions[a.sku].caution = fact  # the owner sees the cost, whatever the reason given
        return f"Noted: no order and no new price for {a.name} today. {fact or ''}".strip(), Step(
            "tool", f"Decided on no change for {a.name} today", product_id=a.product_id
        )

    def save_note(self, request: Note):
        a = self._find(request.sku) if request.sku else None
        self.new_notes.append(request)
        return "Saved. You will see it every morning.", Step(
            "tool", f"Made a note: {request.text}", product_id=a and a.product_id
        )

    def finish(self, request: Summary):
        if open_items := self.undecided():
            names = ", ".join(f"{a.sku} {a.name}" for a in open_items)
            raise Refused(f"These still need a decision: {names}. Use suggest_order, suggest_price or no_change_today.")
        if not self.reviewed and (doubts := self._review()):
            self.reviewed = True
            raise Refused(
                f"Before you finish, look again at this. {doubts} Change the plan, or finish if you are sure."
            )
        if CLAIMS_IT_IS_DONE.search(request.summary):
            raise Refused("Nothing was ordered or changed, you only suggest. Word the summary that way.")
        self.summary = request.summary.strip()
        return "Done. The owner will see your suggestions.", Step("tool", "Finished the check")

    def _review(self) -> str | None:
        """A second pair of eyes: is money going to something that can wait, while something urgent goes short?"""
        short, patient, cheaper = [], [], []
        for sku, decision in self.decisions.items():
            a, advice = self.products[sku], self.recommended.get(sku)
            chosen = a.order.quantity if decision.action == "reorder" else 0
            if advice and advice.waiting_cents >= 1000 and chosen < 0.7 * advice.quantity:
                got = f"gets {chosen} of the {advice.quantity} recommended" if chosen else "gets nothing today"
                short.append(f"{a.name} {got}, and waiting costs {estimate(advice.waiting_cents)} a day")
            elif chosen and advice and advice.waiting_cents < 1000:
                patient.append(f"{a.name} ({estimate(a.order.total_cents)})")
            if decision.action == "do_nothing" and self._cost_of_holding(a):
                cheaper.append(f"{a.name} ({estimate(a.price_match.gain_cents)} in two weeks)")
        doubts = []
        if short:
            doubts.append(f"{'. '.join(short)}. {money(self.left_to_spend())} is left today.")
        if short and patient:
            doubts.append(f"These orders could wait until tomorrow at no cost: {', '.join(patient)}.")
        if cheaper:
            doubts.append(f"You pass up profit by keeping the price of {', '.join(cheaper)}.")
        return " ".join(doubts) or None

    @staticmethod
    def _cost_of_holding(a: Assessment) -> str | None:
        if a.is_low or not a.price_match or a.price_match.gain_cents < 2000:
            return None
        match = a.price_match
        return (
            f"Matching {match.competitor} at {money(match.price_cents)} should earn about "
            f"{estimate(match.gain_cents)} more over two weeks than keeping today's price."
        )

    # --- Fact check -------------------------------------------------------------------------------

    def _fact_check(self, a: Assessment, text: str, order: planner.Order | None = None) -> None:
        """Stop the mistakes a model makes most: a number nobody gave it, and a delivery that is not in time."""
        if re.search(r"\bthe owner\b", text, re.I):
            raise Refused('You are writing to the owner, so say "you" and "your" instead of "the owner".')
        known = self._numbers(f"{self.seen.get(a.sku, '')} {self.background}")
        known += [BUYING_LIMIT_CENTS / 100, self.left_to_spend() / 100, self.left_to_spend(apart_from=a.sku) / 100]
        for number in self._numbers(re.sub(r"\d+\s*%|\b\d{1,2} [A-Z][a-z]{2}\b", "", text)):
            if number >= 20 and not any(abs(number - n) <= max(0.03 * n, 0.5) for n in known):
                raise Refused(
                    f"You wrote {number:g}, but no tool told you that about {a.name}. Use only numbers you were given."
                )
        empty = (order or a.order).days_empty if order or a.order else 0
        if empty and re.search(r"\b(in|on) time\b|before (you|it|stock|they) (run|sell)s? out", text):
            raise Refused(
                f"You wrote that it arrives in time, but {a.name} will be sold out for about {empty} days before a "
                "delivery can land. Correct the text."
            )

    @staticmethod
    def _numbers(text: str) -> list[float]:
        return [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text) if n.strip(",")]

    # --- Shared rules -----------------------------------------------------------------------------

    def left_to_spend(self, apart_from: str | None = None) -> int:
        """Today's limit minus what is approved and what is already suggested."""
        planned = {**self.kept_cents}
        for sku, decision in self.decisions.items():
            planned[sku] = self.products[sku].order.total_cents if decision.action == "reorder" else 0
        planned.pop(apart_from, None)
        return BUYING_LIMIT_CENTS - self.spent_cents - sum(planned.values())

    def undecided(self) -> list[Assessment]:
        return [
            a for a in self.view.assessments if a.flagged and a.sku not in self.decisions and a.sku not in self.settled
        ]

    def _decide(self, a: Assessment, action: str, request) -> None:
        caution = getattr(request, "caution", "").strip()
        caution = None if caution.lower().strip(".") in ("", "none", "n/a", "nothing", "no caution") else caution
        self.decisions[a.sku] = Decision(
            a.product_id, action, request.headline.strip(), request.reason.strip(), caution, "agent"
        )

    def _remember(self, sku: str, text: str) -> None:
        self.seen[sku] = f"{self.seen.get(sku, '')} {text}"

    def _find(self, sku: str) -> Assessment:
        wanted = sku.strip().upper()
        if wanted in self.products:
            return self.products[wanted]
        raise Refused(f"There is no product {sku}. Use the codes from scan_store, for example ELE-01.")

    def _open(self, sku: str) -> Assessment:
        a = self._find(sku)
        if a.sku in self.settled:
            raise Refused(f"{a.name} is settled: {self.settled[a.sku]}.")
        return a

    @staticmethod
    def _full_packs(a: Assessment, quantity: int) -> int:
        return math.ceil(quantity / a.pack_size) * a.pack_size

    @staticmethod
    def _forecast_miss(a: Assessment) -> str | None:
        if a.tested_sold < 20 or abs(a.tested_predicted - a.tested_sold) <= 0.3 * a.tested_sold:
            return None
        return f"far too {'low' if a.tested_predicted < a.tested_sold else 'high'}"

    def _product_id(self, arguments: str) -> int | None:
        try:
            return self.products[json.loads(arguments)["sku"].strip().upper()].product_id
        except (ValueError, KeyError, TypeError, AttributeError):
            return None

    def _attempt(self, name: str, arguments: str) -> str:
        product_id = self._product_id(arguments)
        about = next((f" for {a.name}" for a in self.view.assessments if a.product_id == product_id), "")
        return {
            "suggest_order": f"Tried to suggest an order{about}, but a rule stopped it",
            "suggest_price": f"Tried to suggest a price{about}, but a rule stopped it",
            "finish": "Tried to finish, but some products still needed a decision",
        }.get(name, f"Used {name}{about} in a way that does not work")


TOOLS: dict[str, Tool] = {
    "scan_store": Tool(
        "Start here. Lists the products that need a decision today, what is left of the buying limit, and your notes.",
        Nothing,
        Toolbox.scan_store,
    ),
    "inspect_product": Tool(
        "Everything about one product right now: stock, forecast, prices, and the recommended order if there is one.",
        Product,
        Toolbox.inspect_product,
    ),
    "sales_history": Tool(
        "Eighteen weeks of sales and price changes for one product. Use it to see why a forecast was wrong, or whether "
        "a jump in sales looks lasting.",
        Product,
        Toolbox.sales_history,
    ),
    "test_plan": Tool(
        "Play an idea forward five weeks before suggesting it: an order, a price, or both, with demand as forecast or "
        "higher or lower. Changes nothing.",
        Plan,
        Toolbox.test_plan,
    ),
    "suggest_order": Tool(
        "Suggest an order to the owner. You choose the quantity. Calling it again for the same product replaces your "
        "earlier decision.",
        OrderIdea,
        Toolbox.suggest_order,
    ),
    "suggest_price": Tool(
        "Suggest lowering a price to meet a cheaper competitor. Calling it again for the same product replaces your "
        "earlier decision.",
        PriceIdea,
        Toolbox.suggest_price,
    ),
    "no_change_today": Tool(
        "Decide that nothing is ordered and no price moves for a product today. Removes any suggestion for it.",
        Wording,
        Toolbox.no_change_today,
    ),
    "save_note": Tool(
        "Remember something for other days, such as a preference the owner mentioned or a lesson from today.",
        Note,
        Toolbox.save_note,
    ),
    "finish": Tool(
        "End the morning check. Only works once every product that needed a decision has one.", Summary, Toolbox.finish
    ),
}


def as_json(step: Step) -> dict:
    return asdict(step)
