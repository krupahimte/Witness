"""Backend selection, lazy imports and the live-check entry point (no network)."""

import subprocess
import sys
from pathlib import Path

from witness.sie import check, factory
from witness.sie.backend import NullBackend
from witness.sie.cache import CachedBackend
from witness.sie.client import SIEBackend

ROOT = Path(__file__).parents[1]

PROBE = """
import sys
sys.modules["sie_sdk"] = None  # behave as if sie_sdk were not installed
import witness.sie, witness.sie.client, witness.sie.cache, witness.sie.recorded
import witness.sie.pii, witness.sie.models, witness.sie.factory, witness.sie.check
loaded = [m for m in ("httpx", "requests", "urllib3", "socket", "ssl", "http.client")
          if m in sys.modules]
print(",".join(loaded))
"""


def test_importing_the_sie_layer_loads_no_network_module():
    out = subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout.strip()
    assert out == ""


def test_no_key_gives_the_null_backend(monkeypatch):
    monkeypatch.delenv("SIE_API_KEY", raising=False)
    assert isinstance(factory.backend_from_env(), NullBackend)


def test_key_without_sdk_gives_the_null_backend(monkeypatch):
    monkeypatch.setenv("SIE_API_KEY", "MOCK-not-a-key")
    monkeypatch.setattr(factory, "sdk_available", lambda: False)
    assert isinstance(factory.backend_from_env(), NullBackend)


def test_key_and_sdk_give_a_cached_live_backend_without_connecting(monkeypatch, tmp_path):
    monkeypatch.setenv("SIE_API_KEY", "MOCK-not-a-key")
    monkeypatch.setattr(factory, "sdk_available", lambda: True)
    backend = factory.backend_from_env(tmp_path)
    assert isinstance(backend, CachedBackend) and isinstance(backend.inner, SIEBackend)
    assert backend.cache_dir == tmp_path and backend.inner._client is None


def test_check_refuses_without_the_sdk(monkeypatch, capsys):
    monkeypatch.setattr(check, "sdk_available", lambda: False)
    assert check.main([]) == 1
    assert "sie_sdk not importable" in capsys.readouterr().out


def test_check_proves_a_cache_hit_and_prints_no_text(monkeypatch, capsys, tmp_path):
    # MOCK SDK client returning the RECORDED response for item 1 only.
    from sie_mocks import RESPONSE, MockSDKClient
    one = [dict(RESPONSE[1], id="0")]
    monkeypatch.setattr(check, "SIEBackend", lambda: SIEBackend(client=MockSDKClient(extract=one)))
    assert check.run(str(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "cached=False" in out and "credits=None cached=True" in out
    assert "cache hit verified" in out
    assert "jane.doe" not in out and "10.0.0.12" not in out and "abc123" not in out


def test_make_backend_sie_is_budgeted_and_cached(monkeypatch, tmp_path):
    from witness.sie.budget import BudgetedBackend
    monkeypatch.setenv("SIE_API_KEY", "MOCK-not-a-key")
    monkeypatch.setattr(factory, "sdk_available", lambda: True)
    backend, provenance = factory.make_backend("sie", 5, tmp_path, 2)
    assert isinstance(backend, BudgetedBackend)
    assert isinstance(backend.inner, CachedBackend)
    assert isinstance(backend.inner.inner, SIEBackend)
    assert backend.inner.inner._client is None  # no connection yet
    assert provenance["max_credits"] == 5.0 and provenance["max_credits_per_request"] == 2.0
    assert provenance["cache_dir"] == str(tmp_path.resolve())
    assert provenance["redaction_version"] == "local-redaction-v2"


def test_make_backend_sie_refuses_without_a_cap(monkeypatch, tmp_path):
    import pytest
    monkeypatch.setenv("SIE_API_KEY", "MOCK-not-a-key")
    monkeypatch.setattr(factory, "sdk_available", lambda: True)
    for cap, ceiling in [(None, 2), (5, None), (0, 2), (5, -1)]:
        with pytest.raises(factory.BackendError):
            factory.make_backend("sie", cap, tmp_path, ceiling)


def test_make_backend_none_and_recorded():
    from witness.sie.recorded import RecordedBackend
    backend, provenance = factory.make_backend("none")
    assert isinstance(backend, NullBackend) and provenance["backend"] == "none"
    backend, provenance = factory.make_backend("recorded")
    assert isinstance(backend, RecordedBackend) and provenance["backend"] == "recorded"


def test_make_backend_sie_records_an_absolute_cache_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("SIE_API_KEY", "MOCK-not-a-key")
    monkeypatch.setattr(factory, "sdk_available", lambda: True)
    monkeypatch.chdir(tmp_path)
    backend, provenance = factory.make_backend("sie", 5, Path("relative-cache"), 2)
    assert provenance["cache_dir"] == str(tmp_path.resolve() / "relative-cache")
    assert Path(provenance["cache_dir"]).is_absolute()
    assert backend.inner.cache_dir.is_absolute()


def test_credits_used_is_a_known_zero_only_where_nothing_can_spend():
    from witness.sie.budget import BudgetedBackend
    for kind in ("none", "recorded"):
        backend, provenance = factory.make_backend(kind)
        assert factory.complete_provenance(provenance, backend, [], {})["credits_used"] == 0.0
    budget = BudgetedBackend(NullBackend(), 5, 1)
    budget.credits_unknown = True  # MOCK: a charge came back unknown
    assert factory.complete_provenance({"backend": "sie"}, budget, [], {})["credits_used"] is None
    budget.credits_unknown = False
    assert factory.complete_provenance({"backend": "sie"}, budget, [], {})["credits_used"] == 0.0
    assert factory.complete_provenance({"backend": "MOCK"}, NullBackend(), [], {})[
        "credits_used"] is None
