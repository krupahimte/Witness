"""Person B: `witness scan`, run a repo's tests at one ref and triage every failure.

Wave 0: interfaces only. The data types in `models` are final; the functions in
`target` and `report` are stubs that raise NotImplementedError until filled in.
"""

from witness.scan.models import ScanError, ScanResult, Target

__all__ = ["ScanError", "ScanResult", "Target"]
