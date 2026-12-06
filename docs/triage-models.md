# Triage models (`witness/triage_models.py`)

Person B. Two model stages that run on one failure before any rerun:

| Stage | Slot (`rules.yaml` `models:`) | Recommended model | Output |
|---|---|---|---|
| classify | `classify` | `knowledgator/gliclass-instruct-large-v1.0` (1024 tokens) | `category_guess`, `category_conf`, `axis_order` |
| decide | `decide` | `fastino/GLiNER2.5-Decide` (512 tokens) | `decide`, `decide_conf` |

```python
guess(record, backend, models, *, existing_quarantine=False, min_category_conf=0.5) -> TriageGuess
```

`TriageGuess` fields: `category_guess`, `category_conf`, `decide`, `decide_conf`,
`axis_order` (None = use `rules.axis_order`), `method`, `calls` (one `ModelCall`
per call made), `error` (`"classify: ...; decide: ..."` or None), `notes`
(entries dropped from model output, and rule changes made after the model).

**No accuracy has been measured.** Every test uses a MOCK backend. Nothing
here has seen a real classify or decide response.

## Hard rules

1. **The category never produces a verdict.** It only picks the axis order.
   Every order lists all five axes exactly once, so it changes neither which
   axes run nor how many runs each gets (`axis_runs` is A's).
2. **A route of `infra` is only a suggestion.** `TriageGuess` has no
   `infra_signal` field; only `witness.infra` (deterministic rule) sets it, and
   only `infra_signal` makes the verdict `infra`.
3. **`existing_quarantine` needs evidence.** `guess` takes
   `existing_quarantine: bool = False`. If it is False and the model's top
   route is `existing_quarantine`, the route becomes `needs_reruns` with
   `decide_conf = None` (the model did not give that confidence) and a note.
   *Proposal for Tanishka to confirm:* the caller sets the flag only from a
   real source (for example a skip/xfail marker or quarantine list in the
   repo at that commit).
4. **Stages are independent.** A failure in one (`ModelUnavailable`, slot not
   configured, malformed output, nothing valid left) leaves that stage's fields
   None, writes the reason to `error`, and the other stage still runs. With
   `NullBackend` everything is None and both errors are set.
5. **Output is re-checked** even though the backend checks it too: names not in
   the requested set, confidences outside [0, 1], NaN, booleans and repeats are
   dropped (listed in `notes`). More or fewer than one result is an error.
6. **Deterministic:** the same record and the same backend answers give the same
   `TriageGuess`. Equal scores are broken by name.

## Category set (`CATEGORY_SET_VERSION = "categories-1"`)

This is the list A asked for ("the list of categories their model can guess").
The model is sent the phrase, not the name; the name is what `category_guess`
holds. Changing a name or phrase means bumping `CATEGORY_SET_VERSION`.

| `category_guess` | Phrase sent to the model | Axis order |
|---|---|---|
| `order_dependent` | fails only after certain other tests run | shuffled_order, isolation, repeat, xdist, environment |
| `shared_state_pollution` | global or shared state left by another test | isolation, shuffled_order, repeat, xdist, environment |
| `timing_or_async` | timing, sleep, timeout or async race | repeat, xdist, environment, isolation, shuffled_order |
| `concurrency` | threads, processes or parallel workers clash | xdist, repeat, isolation, shuffled_order, environment |
| `randomness` | unseeded random values | repeat, shuffled_order, isolation, xdist, environment |
| `time_or_timezone` | depends on current date, time or timezone | environment, repeat, isolation, shuffled_order, xdist |
| `environment_or_locale` | depends on env vars, locale or platform | environment, repeat, isolation, shuffled_order, xdist |
| `resource_leak` | leaked files, sockets, ports or memory | isolation, shuffled_order, xdist, repeat, environment |
| `network_or_external` | network call or external service failed | None (rules order) |
| `infra` | CI runner, disk, registry or install problem | None (rules order) |
| `product_regression` | real bug in the code under test | None (rules order) |
| `unknown` | none of these causes is clear | None (rules order) |

`rules.yaml` order today: repeat, environment, isolation, shuffled_order, xdist.
The table is checked at import: it covers exactly the categories, and every
order is a permutation of the five axes.

Known cost: on Windows the environment axis reports `error` (TZ is ignored;
see step-8 handoff, D4). Putting `environment` first for time/locale categories
spends up to 2 error runs there before the budget skips the axis.

## Thresholds (uncalibrated)

| Name | Default | Effect |
|---|---|---|
| `MIN_CATEGORY_CONF` / `min_category_conf` | 0.5 | Below it the category is still reported, but `axis_order` is None |
| `rules.decide_threshold` | `null` | Not applied here; `decide_conf` is passed through raw for the caller |

Both values are guesses. Set them **on development examples only**, never on the
held-out split, and record which examples were used.

## Model input

`build_input(record, max_chars)` is the only text a model sees:

```text
error type: <error_type>
error: <error_signature, max 200 chars, 0x… addresses masked, whitespace collapsed>
frames: <file:symbol of the innermost 4 frames, outermost first, repeats collapsed>
```

No `log_redacted`, no line numbers (they move between commits), no test id
field. A frame inside the test file still carries the test function name.
Caps: 400 characters for each stage. An import-time check makes sure text cap
plus all class phrases (plus 4 per item) stays under 1024 (classify) and
text plus routes stays under 512 (decide), counting one token per character
or fewer. That holds for subword tokenizers; it is not checked against the real
tokenizer.

## What is assumed about SDK response shapes (from docs/sie.md)

- classify: `extract(model, items, labels=[phrases])` → `classifications`
  `[{label, score}]`. From SDK types only; **no recorded response.**
- decide: System One `choice` question with options in `criteria`;
  `system_one_result` → `answers["route"]["probabilities"]` over exactly the
  three routes. The `criteria` key is an **assumption.**
- If a real response does not match, `witness.sie` raises `ModelUnavailable`,
  so `guess` returns that stage empty with the reason in `error`. It fails
  closed; it does not guess.

## Live check (run on Tanishka's laptop, which reaches SIE)

One classify call and one decide call on a made-up, already sanitized record
(`fixtures/triage_models/live-check-record.json`, MOCK). No cache, so both
calls are live and cost credits. Prints no key and no log text.

```bash
SIE_API_KEY=... uv run --with sie-sdk==0.11.6 python - <<'EOF'
from pathlib import Path
from witness.schemas import FailureRecord
from witness.sie.client import SIEBackend
from witness.triage_models import guess
record = FailureRecord.model_validate_json(
    Path("fixtures/triage_models/live-check-record.json").read_text(encoding="utf-8"))
models = {"classify": "knowledgator/gliclass-instruct-large-v1.0",
          "decide": "fastino/GLiNER2.5-Decide"}
result = guess(record, SIEBackend(), models)
for name in ("category_guess", "category_conf", "axis_order", "decide", "decide_conf",
             "error", "notes", "method"):
    print(f"{name}: {getattr(result, name)}")
for call in result.calls:
    print(f"call: task={call.task} model={call.model} revision={call.revision} "
          f"latency={call.latency_s} credits={call.credits} request_id={call.request_id}")
EOF
```

Shapes are confirmed only if: `error` is None, there are exactly 2 calls
(`classify`, `decide`), both have a request id, `category_guess` is one of the
12 names, and `decide` is one of the three routes. One run says nothing about
accuracy; the category for this record is not "expected" to be anything.

If `error` names a shape problem (for example "choice probabilities do not
match the choices" or "classifications missing"), the assumed shape is wrong.
Do not loosen the check here; fix `witness/sie/client.py` / `validate.py` from
the real response, save it under `fixtures/sie_recorded/` as RECORDED, and
add a replay test.

## Not verified

Any live call; the classify and decide response shapes; token counts with the
real tokenizers; whether the phrases or the route names work well zero-shot;
the 0.5 threshold; the axis-order table's effect on runs to verdict.
