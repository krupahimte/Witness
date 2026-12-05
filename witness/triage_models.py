"""Person B: GLiClass category guess and the Decide route.

Two independent model stages on one sanitized text built from a FailureRecord:

1. classify (slot "classify"): a failure-cause category from CATEGORIES. The
   category only chooses the axis ORDER (each axis exactly once). It never
   produces a verdict and never changes which axes run or how many times.
2. decide (slot "decide"): a route from ROUTES. A route never grants a
   verdict. A route of "infra" is only a suggestion: it does NOT set
   infra_signal (TriageGuess has no such field); only witness.infra can.

Either stage may fail (ModelUnavailable, missing slot, malformed output). Its
fields stay None, the reason goes to `error`, and the other stage still runs.
Model output is checked again here: names outside the requested set and
confidences outside [0, 1] are dropped.

Thresholds here are uncalibrated defaults. Set them on development examples
only, never on the held-out split. See docs/triage-models.md.
"""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, get_args

from witness.schemas import Axis, FailureRecord
from witness.sie import models as slots
from witness.sie.backend import Backend, ModelCall, ModelUnavailable

CATEGORY_SET_VERSION = "categories-1"
METHOD_VERSION = f"triage-models-1+{CATEGORY_SET_VERSION}"
DEFAULT_ORDER: list[Axis] = ["repeat", "environment", "isolation", "shuffled_order", "xdist"]

# Fixed category set. Key = category name stored in category_guess; value = the
# short phrase sent to the zero-shot model as the class text. Changing either
# side changes CATEGORY_SET_VERSION (and so METHOD_VERSION and cache keys).
CATEGORIES: dict[str, str] = {
    "order_dependent": "fails only after certain other tests run",
    "shared_state_pollution": "global or shared state left by another test",
    "timing_or_async": "timing, sleep, timeout or async race",
    "concurrency": "threads, processes or parallel workers clash",
    "randomness": "unseeded random values",
    "time_or_timezone": "depends on current date, time or timezone",
    "environment_or_locale": "depends on env vars, locale or platform",
    "resource_leak": "leaked files, sockets, ports or memory",
    "network_or_external": "network call or external service failed",
    "infra": "CI runner, disk, registry or install problem",
    "product_regression": "real bug in the code under test",
    "unknown": "none of these causes is clear",
}

# Category -> axis order to try. None = no specific trigger: use rules.axis_order.
# Every non-None order lists each of the five axes exactly once (checked below).
CATEGORY_TO_ORDER: dict[str, tuple[Axis, ...] | None] = {
    "order_dependent": ("shuffled_order", "isolation", "repeat", "xdist", "environment"),
    "shared_state_pollution": ("isolation", "shuffled_order", "repeat", "xdist", "environment"),
    "timing_or_async": ("repeat", "xdist", "environment", "isolation", "shuffled_order"),
    "concurrency": ("xdist", "repeat", "isolation", "shuffled_order", "environment"),
    "randomness": ("repeat", "shuffled_order", "isolation", "xdist", "environment"),
    "time_or_timezone": ("environment", "repeat", "isolation", "shuffled_order", "xdist"),
    "environment_or_locale": ("environment", "repeat", "isolation", "shuffled_order", "xdist"),
    "resource_leak": ("isolation", "shuffled_order", "xdist", "repeat", "environment"),
    "network_or_external": None,
    "infra": None,
    "product_regression": None,
    "unknown": None,
}

# Routes, exactly the FailureRecord.decide values.
ROUTES: tuple[str, ...] = ("needs_reruns", "infra", "existing_quarantine")

# Uncalibrated. Below this, the category is still reported but axis_order is None.
MIN_CATEGORY_CONF = 0.5

# Model limits from docs/sie.md (catalogue max sequence length, in tokens).
CLASSIFY_MAX_TOKENS = 1024
DECIDE_MAX_TOKENS = 512
# Input caps in characters. A subword token covers at least one character, so
# characters bound tokens from above; PER_ITEM_OVERHEAD covers separator tokens.
CLASSIFY_TEXT_MAX_CHARS = 400
DECIDE_TEXT_MAX_CHARS = 400
SIGNATURE_MAX_CHARS = 200
MAX_FRAMES = 4
PER_ITEM_OVERHEAD = 4


def _check_tables() -> None:
    """Import-time checks: the tables agree and every order is a permutation."""
    every_axis = sorted(get_args(Axis))
    if sorted(DEFAULT_ORDER) != every_axis:
        raise ValueError("DEFAULT_ORDER must list each axis exactly once")
    if set(CATEGORY_TO_ORDER) != set(CATEGORIES):
        raise ValueError("CATEGORY_TO_ORDER must cover exactly the categories")
    for name, order in CATEGORY_TO_ORDER.items():
        if order is not None and sorted(order) != every_axis:
            raise ValueError(f"order for {name!r} must list each axis exactly once")
    phrases = list(CATEGORIES.values())
    if len(set(phrases)) != len(phrases):
        raise ValueError("category phrases must be distinct")
    classify_budget = CLASSIFY_TEXT_MAX_CHARS + sum(len(p) + PER_ITEM_OVERHEAD for p in phrases)
    if classify_budget > CLASSIFY_MAX_TOKENS:
        raise ValueError(f"classify input may exceed {CLASSIFY_MAX_TOKENS} tokens")
    decide_budget = DECIDE_TEXT_MAX_CHARS + sum(len(r) + PER_ITEM_OVERHEAD for r in ROUTES)
    if decide_budget > DECIDE_MAX_TOKENS:
        raise ValueError(f"decide input may exceed {DECIDE_MAX_TOKENS} tokens")
    decide_values = {
        value
        for option in get_args(FailureRecord.model_fields["decide"].annotation)
        for value in get_args(option)
    }
    if set(ROUTES) != decide_values:
        raise ValueError("ROUTES must equal FailureRecord.decide values")


_check_tables()


@dataclass(frozen=True)
class TriageGuess:
    category_guess: str | None = None
    category_conf: float | None = None
    decide: str | None = None  # needs_reruns | infra | existing_quarantine
    decide_conf: float | None = None
    axis_order: list[Axis] | None = None  # None means use rules.axis_order
    method: str = METHOD_VERSION
    calls: list[ModelCall] = field(default_factory=list)
    error: str | None = None
    notes: list[str] = field(default_factory=list)  # rule decisions made after the model


_ADDRESS = re.compile(r"0x[0-9a-fA-F]+")
_SPACE = re.compile(r"\s+")


def _clean(text: str, limit: int) -> str:
    text = _SPACE.sub(" ", _ADDRESS.sub("0x?", text)).strip()
    return text[:limit]


def build_input(record: FailureRecord, max_chars: int) -> str:
    """The only text the models see: error type, signature and stable frames.

    No log text, no test id, no line numbers (they move between commits),
    memory addresses masked. Frames are the innermost MAX_FRAMES, as
    file:symbol, outermost first, repeats collapsed.
    """
    parts = []
    if record.error_type:
        parts.append(f"error type: {_clean(record.error_type, 100)}")
    parts.append(f"error: {_clean(record.error_signature, SIGNATURE_MAX_CHARS)}")
    frames: list[str] = []
    for frame in record.stack_frames[-MAX_FRAMES:]:
        step = f"{frame.file}:{frame.symbol}"
        if not frames or frames[-1] != step:
            frames.append(step)
    if frames:
        parts.append("frames: " + " > ".join(frames))
    return "\n".join(parts)[:max_chars]


def _valid_scores(rows: Any, names: Mapping[str, str]) -> tuple[list[tuple[str, float]], list[str]]:
    """Scores for one text, keeping only known names and confidences in [0, 1].

    `names` maps the text sent to the model to the name stored in the result.
    Returns (kept, highest first, ties by name) and the reasons for drops.
    Raises ValueError when the response is not one item with a score list.
    """
    if not isinstance(rows, list) or len(rows) != 1:
        raise ValueError("expected exactly one result")
    scores = getattr(rows[0], "scores", None)
    if not isinstance(scores, list):
        raise ValueError("result has no score list")  # noqa: TRY004 (bad model output)
    kept: dict[str, float] = {}
    dropped: list[str] = []
    for pair in scores:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            dropped.append("malformed score entry")
            continue
        sent, value = pair
        name = names.get(sent) if isinstance(sent, str) else None
        if name is None:
            dropped.append("name not requested")
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            dropped.append(f"{name}: confidence not a number")
            continue
        value = float(value)
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            dropped.append(f"{name}: confidence outside [0, 1]")
            continue
        if name in kept:
            dropped.append(f"{name}: repeated")
            continue
        kept[name] = value
    ordered = sorted(kept.items(), key=lambda pair: (-pair[1], pair[0]))
    return ordered, dropped


def _record_call(call: Any, calls: list[ModelCall]) -> None:
    if isinstance(call, ModelCall):
        calls.append(call)


def guess(
    record: FailureRecord,
    backend: Backend,
    models: dict[str, str],
    *,
    existing_quarantine: bool = False,
    min_category_conf: float = MIN_CATEGORY_CONF,
) -> TriageGuess:
    """Category guess, axis order and route for one failure. Never a verdict.

    existing_quarantine: True only when there is evidence the test is already
    quarantined. Without it a model route of "existing_quarantine" becomes
    "needs_reruns" (decide_conf None, reason in notes).
    """
    if not 0.0 <= min_category_conf <= 1.0:
        raise ValueError("min_category_conf must be within [0, 1]")
    calls: list[ModelCall] = []
    errors: list[str] = []
    notes: list[str] = []

    category = category_conf = None
    axis_order: list[Axis] | None = None
    phrase_to_name = {phrase: name for name, phrase in CATEGORIES.items()}
    try:
        model = slots.model_for(models, slots.CLASSIFY)
        rows, call = backend.classify(
            model, [build_input(record, CLASSIFY_TEXT_MAX_CHARS)], list(CATEGORIES.values()))
        _record_call(call, calls)
        kept, dropped = _valid_scores(rows, phrase_to_name)
        if dropped:
            notes.append("classify dropped: " + ", ".join(dropped))
        if not kept:
            raise ValueError("no valid category score")
        category, category_conf = kept[0]
        order = CATEGORY_TO_ORDER[category]
        if order is not None and category_conf >= min_category_conf:
            axis_order = list(order)
    except (ModelUnavailable, ValueError) as problem:
        category = category_conf = None
        axis_order = None
        errors.append(f"classify: {problem}")

    route = route_conf = None
    try:
        model = slots.model_for(models, slots.DECIDE)
        rows, call = backend.decide(
            model, [build_input(record, DECIDE_TEXT_MAX_CHARS)], list(ROUTES))
        _record_call(call, calls)
        kept, dropped = _valid_scores(rows, {r: r for r in ROUTES})
        if dropped:
            notes.append("decide dropped: " + ", ".join(dropped))
        if not kept:
            raise ValueError("no valid route score")
        route, route_conf = kept[0]
        if route == "existing_quarantine" and not existing_quarantine:
            notes.append("decide: model said existing_quarantine but no quarantine "
                         "evidence was given; routed to needs_reruns")
            route, route_conf = "needs_reruns", None
    except (ModelUnavailable, ValueError) as problem:
        route = route_conf = None
        errors.append(f"decide: {problem}")

    return TriageGuess(
        category_guess=category,
        category_conf=category_conf,
        decide=route,
        decide_conf=route_conf,
        axis_order=axis_order,
        calls=calls,
        error="; ".join(errors) or None,
        notes=notes,
    )
