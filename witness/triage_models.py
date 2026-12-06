"""Person B: GLiClass category and the Decide route.

Wave 0 stub. The category only chooses the axis ORDER (each axis exactly once).
The route is one of needs_reruns / infra / existing_quarantine and never grants
a verdict. A model route of "infra" does NOT set infra_signal; only
witness.infra can.
"""

from dataclasses import dataclass, field

from witness.schemas import Axis, FailureRecord
from witness.sie.backend import Backend, ModelCall

METHOD_VERSION = "triage-models-stub-0"
DEFAULT_ORDER: list[Axis] = ["repeat", "environment", "isolation", "shuffled_order", "xdist"]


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


def guess(record: FailureRecord, backend: Backend, models: dict[str, str]) -> TriageGuess:
    """Stub: no guesses."""
    return TriageGuess(error="triage models not implemented")
