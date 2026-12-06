"""Adversarial: local redaction of credentials, personal paths and emails.

All secrets below are MOCK values. xfail(strict) tests confirm a FINDING.
"""

import pytest

from witness.extraction import extract
from witness.ingestion import junit
from witness.redaction import redact

COMMIT = "b46da782a7a051081fd51577749cfc0074db0cc6"


@pytest.mark.parametrize(("text", "secret"), [
    ('{"db": {"password": "hunter2-MOCK"}}', "hunter2-MOCK"),
    ("X-Api-Key: MOCKabcd1234", "MOCKabcd1234"),
    (('{"headers": {"Authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJNT0NLIn0'
      '.c2lnbmF0dXJlTU9DSw"}}'), "eyJzdWIiOiJNT0NLIn0"),
    ("Authorization: Basic TU9DSzpodW50ZXIy", "TU9DSzpodW50ZXIy"),
    ("postgres://mock:p%40ss@db.example.invalid/x", "p%40ss"),
    (r"C:\Users\Jane Mock\proj\tests\test_a.py", "Jane Mock"),
    (r"C:\\Users\\jmock\\proj\\x.py", "jmock"),
    ("c:/Users/jmock/proj/x.py", "jmock"),
    ("/home/jmock/proj/tests/test_a.py", "jmock"),
    ("/Users/jmock/proj/x.py", "jmock"),
    ("contact jane.mock+ci@mail.example.co.uk", "jane.mock"),
])
def test_known_secret_shapes_are_redacted(text, secret):
    assert secret not in redact(text).text


@pytest.mark.parametrize("text", [
    "assert 3 == 2 and 7 != 2.5 and 0xdeadbeef",
    "assert token == 3",
    "assert password != 'x'",
    "assert charges == [100, 250]",
    "assert DB_PASSWORD == 3",
    "assert access_token != 2",
    "assert {'cookie': 3} == {'cookie': 2}",
])
def test_assertion_values_survive(text):
    assert redact(text).text == text


def test_secret_keyword_argument_keeps_structure():
    """The redacted value stops at ')' so the comparison survives."""
    assert redact("assert f(api_token=3) == 2").text == \
        "assert f(api_token=<redacted:secret>) == 2"
    assert redact("{'access_token': 42}").text == "{'access_token': <redacted:secret>}"


@pytest.mark.parametrize(("text", "secret"), [
    ("DB_PASSWORD=hunter2-MOCK", "hunter2-MOCK"),
    ("https://api.example.invalid/v1?access_token=MOCKabcdef123456", "MOCKabcdef123456"),
    ("aws_secret_access_key=MOCKwJalrXUtnFEMIK7MDENGbPxRfiCY", "MOCKwJalrXUtnFEMIK7MDENGbPxRfiCY"),
    ("Cookie: sessionid=MOCKabcd1234", "MOCKabcd1234"),
    ("{'Authorization': 'Bearer MOCKs3cr3tvalue'}", "MOCKs3cr3tvalue"),
])
def test_credential_shapes_that_leak(text, secret):
    """FINDING-5 (fixed in local-redaction-v2)."""
    assert secret not in redact(text).text


def test_dict_repr_authorization_is_redacted_through_extraction():
    """FINDING-5 on B's real path: what a requests failure prints reaches log_redacted."""
    message = "assert resp.ok, {'Authorization': 'Bearer MOCKs3cr3tvalue'}"
    data = ('<testsuite timestamp="2026-12-01T10:00:00+00:00"><testcase classname="t" '
            f'name="test_x" nodeid="tests/t.py::test_x"><failure message="{message}">'
            f"E   AssertionError: {message}\n\ntests/t.py:4: AssertionError"
            "</failure></testcase></testsuite>").encode()
    (row,) = junit.read_report(data, repository="mock/repo", artifact_uri="mock://r.xml",
                               commit=COMMIT)
    record = extract(row).record
    assert "<redacted:token>" in record.error_signature
    assert "<redacted:token>" in record.log_redacted
    assert "MOCKs3cr3tvalue" not in record.model_dump_json()


@pytest.mark.xfail(strict=True, reason="FINDING-6: opaque base64 secrets are not redacted")
def test_opaque_base64_secret_is_redacted():
    assert "TU9DSzpodW50ZXIyZXh0cmFsb25nc2VjcmV0" not in redact(
        "secret blob TU9DSzpodW50ZXIyZXh0cmFsb25nc2VjcmV0dmFsdWU=").text


@pytest.mark.xfail(strict=True, reason="FINDING-7: a secret-like dict key redacts the assertion "
                   "value (the closing brace is kept)")
def test_secret_like_key_keeps_assertion_values():
    text = "assert {'token': 42} == {'token': 41}"
    # observed: "assert {'token': <redacted:secret>} == {'token': <redacted:secret>}"
    assert "42" in redact(text).text


@pytest.mark.xfail(strict=True, reason="FINDING-7: git SSH remotes are redacted as emails")
def test_git_ssh_remote_is_not_an_email():
    assert redact("git@github.com:org/repo.git").text == "git@github.com:org/repo.git"
