# Retrieval (`witness/retrieval.py`)

Fills `similar_past` and `cluster_id` from earlier failures of the same test.
Similar text never establishes a common cause; these fields are triage inputs.

```python
from witness.retrieval import find_similar, history_item_from_record

history = [history_item_from_record(r) for r in earlier_records]
result = find_similar(record, history, backend, rules.models)  # k=10, threshold=None
```

Optional keywords: `k`, `threshold`, `cluster_threshold`, `stage="auto"|"match"`.

## Eligibility (before any ranking or model call)

An item is eligible only if all hold; otherwise it goes into `excluded` with a reason.

| Reason | Rule |
|---|---|
| `self` | same `failure_id` as the record |
| `other_repo` | different repo |
| `other_test` | `test_id` not exactly equal (`t.py::test_x[3]` ≠ `t.py::test_x[4]`) |
| `unknown_time` | `failed_at` is None or a naive datetime |
| `future` | `failed_at` later than the record |
| `same_time` | `failed_at` equal to the record (strictly earlier is required) |
| `duplicate` | same `failure_id`, or same text and time, as a kept item; the earliest is kept |

A repeated id in `excluded` gets the key `<failure_id>#2`, `#3`, ... History is
sorted first, so its input order does not change the result. No eligible items →
empty result with `error=None` and no model call. Ineligible text is never sent
to a model.

## Text

`build_query_text(record)`: `Type: message` (first line; hex addresses →
`<addr>`, absolute paths → `<path>`, UUIDs → `<uuid>`, at most 300 chars), then
`at file:symbol` lines, outermost first, innermost 8, no line numbers. **Numbers
are kept** (`witness.signature.normalize_message` hides them, which would make
`assert 3 == 2` equal `assert 7 == 2`; it is not used here).

## Stages

1. **match** (no models): same short exception class and same normalized
   message. Score 1.0 if the `at` frames are also identical, 0.8 otherwise.
   Top-k, ties: more recent first, then `failure_id`.
2. **cosine**: `embed` slot on `[query, *eligible texts]` in one call; top-k by cosine.
3. **rerank**: `rerank` slot on the top-k; final order by rerank score.

`method` is `retrieval-1/match`, `retrieval-1/rerank` or `retrieval-1/none`
(nothing eligible). `calls` holds every `ModelCall` made, including the embed
call when rerank then fails.

## Fallbacks

`ModelUnavailable` anywhere (no backend, slot not set in `rules.yaml`, failed
call, wrong vector count, mixed/zero dimensions, non-finite values, wrong rerank
count) → match-stage result with `error = "ModelUnavailable: ...; used match stage"`.

## `similar_past` and thresholds

`threshold=None`: the ordered candidate ids (top-k). With a threshold: ids with
final score ≥ threshold. Rerank scores and match scores (1.0/0.8) are on
different scales; a threshold meant for rerank also filters the fallback.
**Freeze thresholds on development data before looking at the reported cases;
never tune them on test cases.** No threshold is set in code because no live
scores exist yet.

## `cluster_id`

Default: the query's group = eligible items with the same normalized signature
(an equivalence, so it is a connected group). With `cluster_threshold` and a
successful embed: connected component of the query in the graph of eligible
items linked by cosine ≥ threshold. `cluster_id` = 60 bits of
sha256(repo, test_id, failure_id) of the group's **earliest** member. None when
no eligible item is in the group, so a first-of-its-kind failure gets None.

Why: no fitted clustering (k-means etc.) is used, because a fit would depend on
the whole dataset, including later failures. The id depends only on eligible
(earlier) history, and later failures that join the same group get the same id
as long as the earliest member stays in their history.

## What is tested and what is not

MOCK-tested (`tests/test_retrieval.py`, fake hashing embed and token-overlap
rerank): every exclusion reason; a future near-duplicate changes neither ranking
nor `cluster_id` and is never sent to a model; duplicates; order independence;
`assert 3 == 2` vs `assert 7 == 2`; fallback for each failure point; call
recording; determinism; cosine-graph clustering.

Not verified (needs a live SIE run): real Qwen3 embed/rerank response shapes and
score ranges, whether rerank improves on match, sensible threshold values,
latency and credits. No retrieval quality metric exists; none is claimed.

## Comparing match vs SIE retrieval (for C)

Use identical candidates for both:

```python
from witness.retrieval import eligible_history, build_query_text, match_candidates

eligible, excluded = eligible_history(record, history)       # same set for both
base = find_similar(record, history, backend, models, stage="match")
sie = find_similar(record, history, backend, models)          # check sie.error is None
```

Compare `base.candidates` with `sie.candidates` (ids and order) against the
development judgements. Drop or report separately any case where `sie.error` is
set: that row fell back to match and is not an SIE result. Keep `k` and
`threshold` the same for both runs.
