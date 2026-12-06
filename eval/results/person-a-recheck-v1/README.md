# Updated Person A recheck

Source A `f20bd3dfc69ccb465f8253bc77ff0942fb90f295` includes `5e411fb`, `346c764`, report rename and attribution. The two fresh agent investigations were model-free and did not run attribution, create a PR, or merge anything. E101 remains regression/escalate; E102 is now unknown/escalate. The latter has matching red failures but six passing last-green controls, so a flake is not established.

`no-model/run-*/agent_report.json` preserves A's native report. Adjacent `prediction.json` files are C's normalized evaluation exports, not files claimed to have been written by A. `collection.json` records both hashes and source/record/run provenance. B's collector is not used. Worker compute and wall time remain null because this adapter did not measure them; model calls and spend are known zero. Harness counts are 12 and 9.

`person-a-score.json` reuses the original private frozen constructed answers. `report/` compares it with the earlier B snapshot on the same two causal cases, not the same random E102 draws. The drop from 1/2 to 0/2 unsafe quarantines verifies this counterexample is addressed; one correlated development group cannot establish population safety. Original results remain unchanged in `controlled-development-v1/`.

Independent process/signature receipts and A suite summary are included. Human cause review is still pending. The separate attribution experiment has five-commit windows and component-only metrics under `../attribution-v1/`.
