"""Names of the model slots in rules.yaml `models:` and how to read them.

Code asks for a slot (`pii`, `embed`, ...), never a model ID. The IDs live in
rules.yaml so they can change without a code change. Recommended values, taken
from the recorded `list_models()` output, are in docs/sie.md.
"""

from collections.abc import Mapping

from witness.sie.backend import ModelUnavailable

PII = "pii"            # extract: PII spans in failure text
EXTRACT = "extract"    # extract: ambiguous fields in failure text
CLASSIFY = "classify"  # classify: category guess
DECIDE = "decide"      # decide: pick one route
EMBED = "embed"        # embed: similar past failures
RERANK = "rerank"      # rerank: order retrieved candidates

KEYS = (PII, EXTRACT, CLASSIFY, DECIDE, EMBED, RERANK)


def model_for(models: Mapping[str, str] | None, key: str) -> str:
    """The model ID configured for `key`.

    Raises ModelUnavailable when the slot is not set, so callers take the same
    conservative route as when SIE is down. An unknown key is a programming
    error and raises KeyError.
    """
    if key not in KEYS:
        raise KeyError(f"unknown model slot {key!r}; known: {', '.join(KEYS)}")
    model = (models or {}).get(key)
    if not model:
        raise ModelUnavailable(f"no model configured for {key!r} in rules.yaml models")
    return model
