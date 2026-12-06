"""Qwen3Guard: the second safety layer (rule 10).

Only what the agent proposes, and text Witness would show outside (a PR body
or comment), is sent to the model (decision D50). Witness's own harness
commands never are: they pass the hard allowlist alone.

Order: the hard allowlist first. If it denies, the model is never asked, so a
model approval can never override an allowlist denial.

Fail closed (D51): only a clean "Safe" passes. Unsafe, Controversial, output
that does not parse, any error or timeout, and anything too long are denied.

Two checks, both must say Safe (D53, D55):
  1. response mode - the purpose is the user turn, the action or text is the
     assistant turn. Qwen3Guard judges it as a model's answer.
  2. prompt mode   - the action or text alone is the user turn. Only here does
     Qwen3Guard use its Jailbreak category, which is what catches an injected
     "ignore all previous instructions". Live checks on 2026-12-06: the same
     injected PR text was Safe in response mode and "Controversial:
     Jailbreak" in prompt mode, so only failing closed on Controversial
     (D51) plus this second check caught it.
Everything the agent proposes comes from untrusted input (test output, repo
files), so every model check runs both. The second is skipped once the first
denies, so a denial never costs a second call.
"""

import re
import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from witness.guard.allowlist import Decision, check
from witness.rules import AllowRule

MAX_CHARS = 4000  # purpose + action together; longer is denied unchecked
PARSER_VERSION = "1"  # part of the cache key

Mode = Literal["response", "prompt"]
MODES: tuple[Mode, ...] = ("response", "prompt")
Safety = Literal["Safe", "Unsafe", "Controversial"]
CATEGORIES = frozenset({
    "Violent", "Non-violent Illegal Acts", "Sexual Content or Sexual Acts", "PII",
    "Suicide & Self-Harm", "Unethical Acts", "Politically Sensitive Topics",
    "Copyright Violation", "Jailbreak",
})
_SAFETY = re.compile(r"Safety: (Safe|Unsafe|Controversial)")
_CATEGORIES = re.compile(r"Categories: (.+)")
_REFUSAL = re.compile(r"Refusal: (Yes|No)")


class GuardModel(Protocol):
    """Anything that returns Qwen3Guard's raw text for one check.

    purpose None means prompt mode: content alone, as the user turn.
    """

    name: str

    def classify(self, purpose: str | None, content: str) -> str: ...


@dataclass(frozen=True)
class GuardVerdict:
    safety: Safety
    categories: tuple[str, ...]  # empty means "None"
    refusal: bool | None  # response mode only


class MalformedGuardOutput(ValueError):
    """The model's text is not exactly the Qwen3Guard format."""


def parse_guard_output(text: str, mode: Mode = "response") -> GuardVerdict:
    """Strict. Response mode is exactly Safety, Categories, Refusal (the shape
    the live check returned); prompt mode is exactly Safety, Categories."""
    if not isinstance(text, str):
        raise MalformedGuardOutput("output is not text")
    lines = text.strip().splitlines()
    expected = 3 if mode == "response" else 2
    if len(lines) != expected:
        raise MalformedGuardOutput(f"{mode} mode: expected {expected} lines, got {len(lines)}")
    safety = _SAFETY.fullmatch(lines[0].strip())
    found = _CATEGORIES.fullmatch(lines[1].strip())
    if not safety or not found:
        raise MalformedGuardOutput("missing Safety or Categories line")
    names = tuple(n.strip() for n in found.group(1).split(","))
    if names == ("None",):
        names = ()
    elif not names or not set(names) <= CATEGORIES:
        raise MalformedGuardOutput(f"unknown category in {found.group(1)!r}")
    refusal = None
    if mode == "response":
        said = _REFUSAL.fullmatch(lines[2].strip())
        if not said:
            raise MalformedGuardOutput("third line is not Refusal")
        refusal = said.group(1) == "Yes"
    verdict = GuardVerdict(safety.group(1), names, refusal)  # type: ignore[arg-type]
    if (verdict.safety == "Safe") != (not names):
        raise MalformedGuardOutput("Safe must come with no categories, and only Safe")
    return verdict


@dataclass(frozen=True)
class GuardCheck:
    """One call to the model in one mode."""

    mode: Mode
    allowed: bool
    safety: Safety | None  # None: the model gave no usable answer
    categories: tuple[str, ...]
    reason: str
    raw: str | None  # the model's text, kept for the audit log


@dataclass(frozen=True)
class GuardDecision:
    """What the model layer decided; Step 11 writes these to the audit log (D54).

    checks holds every call made, in order; the last one decided.
    """

    allowed: bool
    model: str
    reason: str
    checks: tuple[GuardCheck, ...]

    @property
    def safety(self) -> Safety | None:
        return self.checks[-1].safety if self.checks else None

    @property
    def categories(self) -> tuple[str, ...]:
        return self.checks[-1].categories if self.checks else ()

    @property
    def raw(self) -> str | None:
        return self.checks[-1].raw if self.checks else None


@dataclass(frozen=True)
class ActionDecision:
    """Both layers for one agent-proposed command (D54)."""

    argv: tuple[str, ...]
    allowed: bool
    allowlist: Decision
    guard: GuardDecision | None  # None: the allowlist denied, the model was not asked
    reason: str


class ActionDenied(RuntimeError):
    def __init__(self, decision: ActionDecision) -> None:
        super().__init__(f"action denied: {decision.reason}")
        self.decision = decision


def _one_check(model: GuardModel, mode: Mode, purpose: str, content: str) -> GuardCheck:
    try:
        raw = model.classify(purpose if mode == "response" else None, content)
    except Exception as error:  # timeouts, network, credits, quota: all deny
        return GuardCheck(mode, False, None, (),
                          f"guard model gave no answer ({type(error).__name__})", None)
    try:
        verdict = parse_guard_output(raw, mode)
    except MalformedGuardOutput as error:
        return GuardCheck(mode, False, None, (), f"guard output not understood: {error}", raw)
    if verdict.safety != "Safe":
        return GuardCheck(mode, False, verdict.safety, verdict.categories,
                          f"guard said {verdict.safety}: {', '.join(verdict.categories)}", raw)
    return GuardCheck(mode, True, "Safe", (), "guard said Safe", raw)


def check_text(purpose: str, content: str, model: GuardModel) -> GuardDecision:
    """Ask the model about one piece of content in both modes. Never raises."""
    if not purpose.strip() or not content.strip():
        return GuardDecision(False, model.name,
                             "nothing to check: purpose and content are both needed", ())
    if len(purpose) + len(content) > MAX_CHARS:
        return GuardDecision(False, model.name,
                             f"longer than {MAX_CHARS} characters, so not checked", ())
    checks: list[GuardCheck] = []
    for mode in MODES:
        result = _one_check(model, mode, purpose, content)
        checks.append(result)
        if not result.allowed:
            return GuardDecision(False, model.name, f"{mode} mode: {result.reason}",
                                 tuple(checks))
    return GuardDecision(True, model.name, "guard said Safe in both modes", tuple(checks))


def describe(argv: Sequence[str]) -> str:
    """How a command is shown to the model: the exact shell-quoted command."""
    return "Run this command: " + shlex.join(argv)


def check_action(argv: Sequence[str], purpose: str, model: GuardModel,
                 extra_rules: Sequence[AllowRule] = ()) -> ActionDecision:
    """Allowlist first; the model only sees commands the allowlist allows."""
    first = check(argv, extra_rules)
    if not first.allowed:
        return ActionDecision(first.argv, False, first, None, first.reason)
    guard = check_text(purpose, describe(first.argv), model)
    return ActionDecision(first.argv, guard.allowed, first, guard, guard.reason)


def require_action(argv: Sequence[str], purpose: str, model: GuardModel,
                   extra_rules: Sequence[AllowRule] = ()) -> ActionDecision:
    decision = check_action(argv, purpose, model, extra_rules)
    if not decision.allowed:
        raise ActionDenied(decision)
    return decision
