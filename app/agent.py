"""The agent: a model in a loop, with tools.

    ask the model what to do next
    if it wants tools: run them, hand back the answers, ask again
    if it does not: it is finished

Nobody tells it which steps to take. The model decides what to look at, what to test and when it knows enough. What
it may do is limited by the toolbox, and how long it may go on is limited here.

It works with any service that speaks the OpenAI chat format and can call tools: Google Gemini's free tier by
default, a model on your own computer through Ollama, or a paid one.
"""

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

import openai

from . import config
from .config import AGENT_MAX_TURNS, MIN_MARGIN
from .toolbox import Step, Toolbox

log = logging.getLogger("planner.agent")

INSTRUCTIONS = f"""\
You run purchasing and pricing for a small online store. Every morning you check the store, work out what needs \
doing, and leave the owner a short list of suggestions to approve or reject. You cannot order anything or change a \
price yourself.

A good morning
- Every product that needs a decision has one, even if the decision is to leave it alone.
- The day's buying limit goes where waiting until tomorrow would cost the most. There is often not enough for \
everything. A product that can wait a day at no cost should wait, and a very large order can be made smaller, so that \
everything urgent fits.
- The owner can trust each suggestion because you checked it.

How to work
- Start with scan_store. Then decide for yourself which products are clear and which need digging.
- Clear cases need no investigation beyond what scan_store and inspect_product tell you. Spend your effort where a lot \
of money is involved, the forecast was recently wrong, or two signs point in different directions.
- Plan the whole day's spending before you make the first suggestion.
- The forecast is a calculation, not the truth. Where it was far off, read the sales history to find out why: a jump \
in demand, a competitor's price, days sold out. Then test what happens if demand turns out higher or lower.
- You choose the quantity. The recommended order covers the wait for the delivery plus two weeks. Order less if \
money is tight or a jump in sales may not last.
- If stock is low, do not lower the price as well: it only empties the shelf sooner.
- Match a competitor's price when it should earn more than keeping yours, and never below a {MIN_MARGIN:.0%} margin.
- The owner's notes count more than your own judgement.
- When a tool refuses, read the reason and change your plan.
- Ask for several tools at once when they do not depend on each other. It saves time.
- When everything is decided, use finish.

When the owner writes to you
- Reply to them directly, as "you". Answer the question first, in two or three plain sentences. Look things up \
instead of guessing.
- If they tell you something new, change your suggestion with the tools and say what you changed.
- Use save_note when they tell you something that will matter on other days.
- If you could not make a change, say so. Never describe a change that a tool refused.
- You only deal with this store's stock, orders and prices. For anything else, reply with one sentence saying that, \
and do not do it.

Writing for the owner, who reads on a phone between other jobs
- Say "you" and "your", never "we" or "our". Use plain words and the numbers that decided it, and only numbers you \
got from the tools.
- You only suggest. Never write that something was ordered or that a price was changed.
- A caution names one specific thing that could make the suggestion wrong. Leave it empty if there is none.
- Check every sentence against what the tools told you. The owner loses trust in you after one wrong number.
- Avoid trade terms such as reorder point, safety stock, SKU, undercut or elasticity. Use names, not codes.
- Headlines say what to do and why. For example: "Order 600 now: sells out Saturday"."""

MORNING = "Good morning. Please do today's check."


class Unavailable(Exception):
    """The agent cannot work right now. The message is written for the dashboard."""


@dataclass
class Result:
    conversation: list[dict]
    reply: str
    model: str
    stopped_early: str | None = None  # why, if it did not finish by itself


def is_connected() -> bool:
    return bool(config.AGENT_API_KEY)


def run(conversation: list[dict], request: str, toolbox: Toolbox, watch: Callable[[Step], None]) -> Result:
    """Give the agent a request and let it work until it is done. `conversation` is what was said before."""
    messages = [*conversation] or [{"role": "system", "content": INSTRUCTIONS}]
    messages.append({"role": "user", "content": request})
    service = openai.OpenAI(
        api_key=config.AGENT_API_KEY, base_url=config.AGENT_BASE_URL, timeout=config.AGENT_TIMEOUT, max_retries=0
    )
    line = Line()
    nudged = corrected = False

    for _ in range(AGENT_MAX_TURNS):
        answer = _ask(service, line, messages, toolbox.schemas())
        messages.append(_keep(answer))
        if answer.content and answer.tool_calls:
            watch(Step("agent", answer.content.strip()))

        for call in answer.tool_calls or []:
            text, step = toolbox.use(call.function.name, call.function.arguments)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": text})
            watch(step)

        if answer.tool_calls and not toolbox.summary:
            continue
        if not conversation and toolbox.undecided() and not nudged:
            nudged = True  # small models sometimes describe their plan instead of carrying it out
            messages.append({"role": "user", "content": "Please carry that out with your tools, then use finish."})
            continue
        if conversation and toolbox.failed and not corrected:
            corrected = True  # its words must match what really happened
            names = ", ".join(toolbox.products[sku].name for sku in toolbox.failed)
            messages.append(
                {
                    "role": "user",
                    "content": f"(Nothing changed for {names}: your last suggestion was "
                    "refused. Put it right with the tools, or answer again and say what really stands.)",
                }
            )
            continue
        return Result(messages, (answer.content or toolbox.summary or "").strip(), line.model)

    return Result(messages, "", line.model, f"it did not finish within {AGENT_MAX_TURNS} rounds")


_rests_until: dict[str, float] = {}  # models that are busy or used up, and when to try them again


class Line:
    """The models, in order of preference. Free ones are often busy, so this one answers while that one rests."""

    def __init__(self):
        self.model = self._first_awake() or config.AGENT_MODELS[0]
        self.patience = 90.0  # seconds a run may spend waiting when every model is resting

    @staticmethod
    def _first_awake() -> str | None:
        return next((m for m in config.AGENT_MODELS if _rests_until.get(m, 0) <= time.monotonic()), None)

    def rest(self, seconds: float, problem: str) -> None:
        """Give the current model a rest and move on to the next. When all are resting, wait for the first one back."""
        log.info("%s %s, resting it for %.0f seconds", self.model, problem, seconds)
        _rests_until[self.model] = time.monotonic() + seconds
        while not (awake := self._first_awake()):
            pause = min(_rests_until[m] for m in config.AGENT_MODELS) - time.monotonic()
            if pause > self.patience:
                raise Unavailable(f"the AI service {problem}")
            time.sleep(max(pause, 0.1))
            self.patience -= max(pause, 0.1)
        self.model = awake


def _ask(service: openai.OpenAI, line: Line, messages: list[dict], tools: list[dict]):
    """Put one question to the model, or to the next one in line if it cannot answer."""
    while True:
        model = line.model
        try:
            reply = service.chat.completions.create(model=model, messages=messages, tools=tools)
            if reply.choices:
                return reply.choices[0].message
            line.rest(30, "sent an empty answer")
        except (openai.AuthenticationError, openai.PermissionDeniedError) as error:
            log.warning("The key was refused: %s", error)
            raise Unavailable("the AI service did not accept the key") from error
        except openai.BadRequestError as error:
            log.warning("The request was refused: %s", error)
            raise Unavailable("the AI service refused the request") from error
        except openai.RateLimitError as error:
            line.rest(_retry_after(error), "has used up its free allowance for now")
        except openai.APITimeoutError:
            line.rest(240, "is too slow right now")
        except openai.APIError:  # overloaded, gone or unreachable
            line.rest(8, "is overloaded or not reachable")
        if line.model != model:
            _forget_signatures(messages)


def _retry_after(error: openai.RateLimitError) -> float:
    """Google says how long to wait: seconds for the per-minute limit. The daily one comes back tomorrow."""
    text = f"{error.body} {error}"
    found = re.search(r"retry(?:Delay\W+| in )([\d.]+)s", text)
    return float(found[1]) + 1 if found and "PerDay" not in text else 3600.0


def _keep(answer) -> dict:
    """The model's message in the form it must be sent back in, with any extra fields the service added."""
    message = answer.model_dump(exclude_none=True)
    return {key: message[key] for key in ("role", "content", "tool_calls") if key in message}


def _forget_signatures(messages: list[dict]) -> None:
    """Gemini signs its tool calls, and another model cannot use that signature. This is Google's own stand-in."""
    for message in messages:
        for call in message.get("tool_calls", []):
            if "extra_content" in call:
                call["extra_content"] = {"google": {"thought_signature": "skip_thought_signature_validator"}}
