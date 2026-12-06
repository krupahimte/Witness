# SIE layer (`witness.sie`)

Every model call goes through a `Backend` (`witness/sie/backend.py`). Without
`sie_sdk`, an API key or a configured model, calls raise `ModelUnavailable` and
callers keep the deterministic result.

| Module | What |
|---|---|
| `backend.py` | Protocol, `ModelCall`, `ModelUnavailable`, `NullBackend` (Wave 0 contract) |
| `client.py` | `SIEBackend`: live calls through `sie_sdk` (imported on first call) |
| `validate.py` | Response checks shared by live, recorded and cached results |
| `cache.py` | `CachedBackend(inner, cache_dir)`, default `runs/sie-cache` |
| `recorded.py` | `RecordedBackend`: RECORDED replay of `fixtures/sie_recorded/` |
| `models.py` | Model slot names and `model_for(models, key)` |
| `pii.py` | `model_redact(text, backend, models)`: second PII pass |
| `factory.py` | `backend_from_env()` |
| `check.py` | One-command live check |

## Model slots (`rules.yaml` `models:`)

Code asks for a slot; the ID comes from `rules.yaml`. `models: {}` is still the
committed value, so every slot is unavailable until Tanishka sets them.
Recommended values, from the recorded `list_models()` (5 Dec 2026):

| Slot | Task | Model | Catalogue revision | Max seq. |
|---|---|---|---|---|
| `pii` | extract | `superlinked/pii-redact` | `1fcf13e85f4eef5394e1fcd406cf2ca9ea82351d` | 384 |
| `extract` | extract | `fastino/gliner2-large-v1` | `b122b11eeaee4dabd32bed80412f3234c0d0e943` | 512 |
| `classify` | classify | `knowledgator/gliclass-instruct-large-v1.0` | `825e5478c1bf4bffbf297690517097ccbdb2e006` | 1024 |
| `decide` | decide | `fastino/GLiNER2.5-Decide` | `7ee5da4c2415e32259bcdc0b1a7367c32ce8d6f6` | 512 |
| `embed` | embed | `Qwen/Qwen3-Embedding-4B` (dense 2560) | `5cf2132abc99cad020ac570b19d031efec650f2b` | 32768 |
| `rerank` | rerank | `Qwen/Qwen3-Reranker-0.6B` | `e61197ed45024b0ed8a2d74b80b4d909f1255473` | 32768 |

```yaml
models:
  pii: superlinked/pii-redact
  extract: fastino/gliner2-large-v1
  classify: knowledgator/gliclass-instruct-large-v1.0
  decide: fastino/GLiNER2.5-Decide
  embed: Qwen/Qwen3-Embedding-4B
  rerank: Qwen/Qwen3-Reranker-0.6B
```

## How each task maps to `sie_sdk` 0.11.6

| Task | SDK call | Evidence |
|---|---|---|
| extract | `extract(model, items, [entity types])` → `entities` | Recorded real response (pii-redact) |
| classify | `extract(model, items, [classes])` → `classifications` | SDK types only; no recorded response |
| decide | `extract` with `system_one_request` / `system_one_result`, one `choice` question per text | SDK source; the `criteria` key for choice options is an **assumption** |
| embed | `encode(model, items, output_types=["dense"])` → `dense` | SDK source only |
| rerank | `score(model, {"text": query}, items)` → `scores[{item_id, score}]` | SDK source only |

Only the pii-redact shape has been seen in a real response. The others fail
closed: any mismatch with the expected shape raises `ModelUnavailable`.

## Checks on every response

Count equals inputs; echoed item ids in order; no item error; entity offsets
inside the text and `text == input[start:end]`; entity types and classes only
from the request; scores in [0, 1] (not for rerank scores, which are not assumed
to be probabilities); decide probabilities over exactly the requested choices;
embeddings all the same length, equal to the catalogue `dims.dense` when known,
finite; rerank scores cover each document once.

## Cost, revision, timeouts

- `ModelCall.credits` is the request's `credits_debited` (decimal if given). The
  SDK repeats request metadata on every batch item, so it is read once, not
  summed: the recorded 2-item call cost 2 credits, not 4. None = not reported.
- `ModelCall.revision` is the catalogue revision (`get_model`, same as
  `models.json`). The gateway's execution revision (a bundle hash) is in
  `SIEBackend.last_execution_revision`.
- Connect 10 s, read 60 s, SDK capacity/model-loading waits capped at 120 s,
  at most 1 out-of-memory retry. Witness adds no retry; read timeouts are not
  retried because the server may still be working and charging.
- Nothing logs input text, spans or the key. Errors carry the SDK error class name.

## Cache

Key = sha256 of (format version, model, catalogue revision, task, input as sent,
task parameters, preprocessing version = `witness.redaction.VERSION`). Any change
misses. Unknown revision → cache bypassed. Files hold no input text (spans are
stored as offsets and rebuilt, then re-checked). A hit returns `cached=True`,
`latency_s` = file read time, `credits=None` (no new spend; the original spend
stays in the file), and the original `request_id`.

## PII step

`model_redact(log_redacted, backend, models)` runs on text that already went
through `witness.redaction`. It replaces verified spans with
`<redacted:pii-<type>>` and counts them as `pii_<type>`. It ignores spans that
touch a local placeholder or score below 0.5 (uncalibrated), and keeps a span
that is only a number on a Python assertion line (counted
`pii_kept_assertion_number`) because assertion operands drive signature
matching. Text is cut into pieces of at most 300 characters on line boundaries
(the model reads 384 tokens; the recorded call used about one token per
character). On `ModelUnavailable` it returns the input unchanged with `error`.

## Live check (on a machine that reaches SIE)

```text
SIE_API_KEY=... uv run --with sie-sdk==0.11.6 python -m witness.sie.check
```

One pii-redact call on a made-up line (the recorded item 1), then the same call
again. Expected: call 1 `cached=False` with credits and both revisions, call 2
`credits=None cached=True`, then `cache hit verified`. Prints no text or key;
the cache goes to a temporary folder unless `--cache-dir` is given. Compare the
entity types with the recorded response (email address, ip address, unique
identifier).

## Not verified here

The cloud build machine cannot reach SIE. Verified offline: SDK signatures bind
for every call used (`sie-sdk` 0.11.6 installed temporarily, then removed), and
the recorded response passes all checks. Not verified: any live call; classify,
decide, embed and rerank response shapes; how pii-redact handles items over 384
tokens; whether character offsets stay correct for non-ASCII text (a mismatch is
rejected, not silently accepted).
