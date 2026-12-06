"""Person B: the deterministic infrastructure rule that sets `infra_signal`.

Only this rule may set `infra_signal`; a model suggestion never can. A's
verdict engine gives the flag priority and answers `infra` with escalation and
zero reruns, so a false positive here hides a possible product regression.
The rule therefore says "infra" only on one of two kinds of evidence:

  strong  a runner/platform signature that test or product code cannot
          plausibly print (runner lost, disk full on the runner, the runner
          process OOM-killed, container image pull failed). One is enough.
  weak    an infra-class signature (DNS, registry connection, registry HTTP
          5xx, registry TLS) PLUS at least MIN_UNRELATED other tests of the
          same repo failing with the same class within WINDOW of failed_at.

A timeout on its own never counts: an application bug fits it equally well.
Text that looks like test source, an assertion, or a mocked dependency is not
searched or vetoes the match (see `_searchable_lines` and `MOCK_MARKERS`).
Deterministic: no I/O, no clock, no model calls. Details: docs/infra-rule.md.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from witness.schemas import FailureRecord

RULE_VERSION = "infra-v1"

# Corroboration constants (part of RULE_VERSION: change them, bump it).
WINDOW = timedelta(minutes=15)  # either side of record.failed_at, inclusive
MIN_UNRELATED = 3               # distinct other tests, same repo, same class


def _p(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# Hosts whose failure is the CI environment's problem, not the product's.
_REGISTRY = (r"(?:pypi\.org|files\.pythonhosted\.org|test\.pypi\.org"
             r"|registry\.npmjs\.org|registry-1\.docker\.io|index\.docker\.io"
             r"|ghcr\.io|quay\.io|conda\.anaconda\.org|repo\.anaconda\.com"
             r"|objects\.githubusercontent\.com|codeload\.github\.com)")
# A host that is not this machine: a refused localhost port is a test bug.
_REMOTE_HOST = r"(?!localhost\b|127\.|0\.0\.0\.0|\[?::1\]?)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"

# id -> pattern. Ids are "<kind>.<class>.<variant>"; the class is what
# corroborating failures must share.
STRONG_PATTERNS: dict[str, re.Pattern[str]] = {
    "strong.runner_lost.github": _p(
        r"\bThe (?:self-hosted|hosted) runner: .{1,200}? lost communication with the server"),
    "strong.runner_lost.shutdown": _p(r"\bThe runner has received a shutdown signal\b"),
    "strong.runner_lost.gitlab_system": _p(r"\bERROR: Job failed \(system failure\)"),
    "strong.disk_full.enospc": _p(r"\[Errno 28\] No space left on device\b"),
    "strong.disk_full.runner": _p(
        r"\bSystem\.IO\.IOException: No space left on device\b"
        r"|\bYou are running out of disk space\b"),
    "strong.oom_kill.runner_process": _p(
        r"\bOut of memory: Killed process \d+ \((?:Runner\.Worker|Runner\.Listener"
        r"|gitlab-runner|dockerd|containerd)\)"),
    "strong.image_pull.docker": _p(
        r"\bError response from daemon: (?:pull access denied|manifest for \S+ not found"
        r"|Get \"?https://\S+\"?: (?:net/http|dial tcp|context deadline))"),
    "strong.image_pull.kubernetes": _p(r"\b(?:ErrImagePull|ImagePullBackOff)\b"),
    "strong.image_pull.actions": _p(r"\bDocker pull failed with exit code \d+"),
}

WEAK_PATTERNS: dict[str, re.Pattern[str]] = {
    "weak.dns.temporary_failure": _p(r"\bTemporary failure in name resolution\b"),
    "weak.dns.unknown_name": _p(r"\bName or service not known\b"),
    "weak.dns.macos": _p(r"\bnodename nor servname provided, or not known\b"),
    "weak.dns.windows": _p(r"\bgetaddrinfo failed\b"),
    "weak.dns.urllib3": _p(r"\bNameResolutionError\b|\bFailed to resolve '[^']+'"),
    "weak.dns.curl": _p(r"\bCould not resolve host: \S+"),
    "weak.registry_connect.pip_retry": _p(
        r"\bRetrying \(Retry\(total=\d+.{0,120}?\)\) after connection broken by .{0,300}?"
        r"(?:/simple/|/packages/)"),
    "weak.registry_connect.refused_reset": _p(
        rf"\b{_REGISTRY}\b.{{0,300}}?(?:Connection refused|Connection reset by peer"
        rf"|ConnectionResetError|RemoteDisconnected)"),
    "weak.registry_connect.external_refused": _p(
        rf"\bHTTPS?ConnectionPool\(host='{_REMOTE_HOST}', port=\d+\).{{0,300}}?"
        rf"(?:\[Errno 111\] Connection refused|\[Errno 104\] Connection reset by peer)"),
    "weak.registry_http_5xx.pip": _p(rf"\bHTTP error 5\d\d while getting https?://{_REGISTRY}"),
    "weak.registry_http_5xx.status": _p(
        rf"\b(?:502 Bad Gateway|503 Service Unavailable|504 Gateway Time-?out)\b"
        rf".{{0,200}}?\b{_REGISTRY}\b|\b{_REGISTRY}\b.{{0,200}}?"
        rf"\b(?:502 Bad Gateway|503 Service Unavailable|504 Gateway Time-?out)\b"),
    "weak.registry_tls.verify": _p(
        rf"\b{_REGISTRY}\b.{{0,300}}?CERTIFICATE_VERIFY_FAILED"
        rf"|CERTIFICATE_VERIFY_FAILED.{{0,300}}?\b{_REGISTRY}\b"),
}

# Any of these anywhere in the log (source lines included) means the test may
# have produced the "infra" text itself through a fake. The rule then stays
# silent: a false negative only costs reruns, a false positive hides a bug.
# Case-sensitive on purpose, so the "[MOCK]" tag on synthetic fixtures is not one.
MOCK_MARKERS = re.compile(
    r"\b(?:Mock|MagicMock|AsyncMock|NonCallableMock|unittest\.mock|mock\.patch"
    r"|side_effect|mocker|monkeypatch|requests_mock|responses\.add|httpretty|respx"
    r"|aioresponses|pytest_httpserver|vcr|pytest\.raises)\b")

# A pytest source excerpt line ("    x = 1", ">   assert ...") or an assertion.
_SOURCE_LINE = re.compile(r"^(?:\s|>)")
_ASSERTION = re.compile(r"\bassert", re.IGNORECASE)


@dataclass(frozen=True)
class Concurrent:
    """Another failure seen near the same time, used for corroboration."""

    failure_id: str
    repo: str
    test_id: str
    failed_at: datetime
    error_signature: str


@dataclass(frozen=True)
class InfraEvidence:
    """The rule's answer plus everything needed to audit it."""

    signal: bool
    rule_version: str
    reasons: list[str] = field(default_factory=list)
    matched_patterns: list[str] = field(default_factory=list)
    corroborating_ids: list[str] = field(default_factory=list)


def concurrent_from_record(record: FailureRecord) -> Concurrent:
    """The corroboration view of another ingested failure."""
    return Concurrent(record.failure_id, record.repo, record.test_id,
                      record.failed_at, record.error_signature)


def _searchable_lines(text: str) -> list[str]:
    """Lines that are output, not test source or an assertion about text."""
    return [line for line in text.splitlines()
            if line.strip() and not _SOURCE_LINE.match(line) and not _ASSERTION.search(line)]


def _record_texts(record: FailureRecord) -> list[str]:
    texts = _searchable_lines(record.log_redacted)
    head = f"{record.error_type or ''}: {record.error_signature}"
    if not _ASSERTION.search(head):  # an AssertionError's text is the test's claim
        texts.append(head)
    return texts


def _match(patterns: dict[str, re.Pattern[str]], texts: Sequence[str]) -> list[str]:
    return [pid for pid, pattern in patterns.items() if any(pattern.search(t) for t in texts)]


def _class(pattern_id: str) -> str:
    return pattern_id.split(".")[1]


def _base_test(test_id: str) -> str:
    """Parametrized ids of one test function count as the same test."""
    return test_id.split("[", 1)[0]


def infra_evidence(
    record: FailureRecord,
    concurrent: Sequence[Concurrent] = (),
    *,
    window: timedelta = WINDOW,
    min_unrelated: int = MIN_UNRELATED,
) -> InfraEvidence:
    """Decide whether verified infrastructure evidence exists for this failure.

    concurrent: other failures the orchestrator ingested (any repo, any time);
    this function filters them. The record itself may be included: it is
    ignored, as are the same test's retries and other parametrizations.
    """
    texts = _record_texts(record)
    strong = _match(STRONG_PATTERNS, texts)
    weak = _match(WEAK_PATTERNS, texts)
    matched = strong + weak

    def answer(signal: bool, reasons: list[str], ids: Sequence[str] = ()) -> InfraEvidence:
        return InfraEvidence(signal, RULE_VERSION, reasons, matched, sorted(ids))

    if not matched:
        return answer(False, ["no infrastructure signature in the failure text"])
    if mock := MOCK_MARKERS.search(record.log_redacted):
        return answer(False, [(
            f"infra-like text found ({', '.join(matched)}) but the log mentions "
            f"{mock.group(0)!r}: the test may have produced it through a fake")])
    if strong:
        return answer(True, [f"runner/platform signature: {pid}" for pid in strong])

    own = _base_test(record.test_id)
    candidates: list[Concurrent] = []
    skipped: list[str] = []
    for other in concurrent:
        if other.failure_id == record.failure_id or other.repo != record.repo:
            continue
        if _base_test(other.test_id) == own:
            continue  # the same test failing again is not independent evidence
        if other.failed_at.tzinfo is None:
            skipped.append(other.failure_id)
            continue
        if abs(other.failed_at - record.failed_at) <= window:
            candidates.append(other)

    reasons: list[str] = []
    if skipped:
        reasons.append(f"ignored {len(skipped)} concurrent failure(s) with no time zone")
    for infra_class in sorted({_class(pid) for pid in weak}):
        class_patterns = {pid: p for pid, p in WEAK_PATTERNS.items() if _class(pid) == infra_class}
        sharing = [c for c in candidates
                   if not _ASSERTION.search(c.error_signature)
                   and _match(class_patterns, [c.error_signature])]
        tests = {_base_test(c.test_id) for c in sharing}
        if len(tests) >= min_unrelated:
            reasons.append(
                f"{infra_class} signature corroborated by {len(tests)} unrelated test(s) "
                f"of {record.repo} within {window} (need {min_unrelated})")
            return answer(True, reasons, [c.failure_id for c in sharing])
        reasons.append(
            f"{infra_class} signature but only {len(tests)} unrelated test(s) of "
            f"{record.repo} failed the same way within {window} (need {min_unrelated})")
    return answer(False, reasons)
