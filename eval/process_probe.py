"""Bounded Windows normal-exit child cleanup probe; child exits in two seconds."""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from witness.harness.process import run_process


def probe(private: Path) -> dict:
    private = private.resolve()
    if private.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("probe artifacts must stay outside the source checkout")
    private.mkdir(parents=True, exist_ok=False)
    marker = private/"child-finished-after-parent.txt"
    child = f"import time; from pathlib import Path; time.sleep(2); Path({str(marker)!r}).write_text('finished')"
    parent = f"import subprocess,sys; subprocess.Popen([sys.executable,'-c',{child!r}]); print('parent exits')"
    environment = {k: v for k, v in os.environ.items() if k.upper() != "SIE_API_KEY"}
    result = run_process([sys.executable, "-c", parent], private, environment, 10., private/"parent.log")
    time.sleep(3)
    report = dict(platform=sys.platform, parent_exit_status=result.exit_status,
                  parent_timed_out=result.timed_out, child_completed_after_parent=marker.exists(),
                  source_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip())
    (private/"result.json").write_text(json.dumps(report, indent=2)+"\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private", type=Path, required=True)
    print(json.dumps(probe(parser.parse_args().private)))
