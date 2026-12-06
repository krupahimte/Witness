import json
import shutil
from pathlib import Path

import pytest

from eval.publication import audit, freeze_artifacts


def test_publication_detects_artifact_tampering(tmp_path):
    file = tmp_path/"eval/results/summary.json"
    file.parent.mkdir(parents=True)
    file.write_text('{"scope":"TOY"}')
    manifest = tmp_path/"release/artifacts.json"
    freeze_artifacts(tmp_path, manifest)
    assert audit(tmp_path, manifest)["artifact_hashes"] == 1
    file.write_text('{"scope":"changed"}')
    with pytest.raises(ValueError, match="artifact changed"):
        audit(tmp_path, manifest)


def test_publication_rejects_escaping_and_duplicate_paths(tmp_path):
    manifest = tmp_path/"manifest.json"
    manifest.write_text(json.dumps({"version": 1, "files": [{"path": "../outside", "sha256": "0"*64}]}))
    with pytest.raises(ValueError, match="escapes"):
        audit(tmp_path, manifest)
    manifest.write_text(json.dumps({"version": 1, "files": [{"path": "x", "sha256": "0"*64}]*2}))
    with pytest.raises(ValueError, match="duplicate"):
        audit(tmp_path, manifest)


def test_rehashed_transport_cannot_change_native_decision(tmp_path):
    # A self-consistent new byte manifest must not hide a changed scorer row.
    source = Path(__file__).resolve().parents[1]/"eval/results/person-b-integration-v1/no-model"
    target = tmp_path/"eval/results/no-model"
    shutil.copytree(source, target)
    file = target/"predictions.jsonl"
    prediction = json.loads(file.read_text())
    prediction.update(verdict="infra", action="release")
    file.write_text(json.dumps(prediction)+"\n")
    manifest = tmp_path/"manifest.json"
    freeze_artifacts(tmp_path, manifest)
    with pytest.raises(ValueError, match="transport changed"):
        audit(tmp_path, manifest)
