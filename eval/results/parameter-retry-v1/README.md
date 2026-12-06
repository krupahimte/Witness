# Parameter collection repair

C011 (ImportError) and C012 (TypeError) previously had zero collected targets for the repeat trigger. pytest-repeat changes parametrized node IDs before pytest node selection. The adapter now selects the original function with its simple parameter keyword and checks the exact parameter identity/count in JUnit; a neighbouring parameter cannot satisfy that check.

Two new control/trigger pairs were run per candidate. Each control executes its target once; each repeat probe executes it twice in one process. All 12 target executions passed, with no collection blocker. This establishes successful collection, not absence of flakiness or a verified cause. Both cases remain unresolved; the old failed attempts in `eval/tripwire.csv` remain preserved as historical attempts.

`observations.json` records actual target identities, outcomes, UTC starts, dependency versions, selection arguments and XML hashes. Raw XML/logs remain private. The initial retry also exposed missing pip in a uv-created candidate environment; those raw attempts remain private. Dependency inventory now uses the candidate interpreter's importlib.metadata without installing pip or changing dependencies.

No SIE requests were made. This repair changes the latest natural pilot inventory to 15 attempted, 1 reproduced-pending-review, 14 unresolved and 0 collection-blocked. Verified natural causes remain zero.
