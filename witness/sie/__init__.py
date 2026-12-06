"""Person B: the boundary between Witness code and SIE models.

Everything that calls a model goes through a `Backend`. Code never needs the
`sie_sdk` package to import: without a working backend every call raises
`ModelUnavailable`, and triage carries on with empty model fields.
"""

from witness.sie.backend import (
    Backend,
    ModelCall,
    ModelUnavailable,
    NullBackend,
)

__all__ = ["Backend", "ModelCall", "ModelUnavailable", "NullBackend"]
