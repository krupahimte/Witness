"""Import local historical reports into a normalized JSONL snapshot."""

import argparse
import hashlib
import os
import tempfile
from collections import Counter
from pathlib import Path
from xml.etree.ElementTree import ParseError

from . import junit, test_flare
from .models import deduplicate


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(file.name)
    try:
        with file:
            file.write(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    formats = parser.add_subparsers(dest="format", required=True)
    junit_parser = formats.add_parser("junit")
    flare_parser = formats.add_parser("test-flare")
    for command in (junit_parser, flare_parser):
        command.add_argument("reports", type=Path, nargs="+")
        command.add_argument("--repository", required=True)
        command.add_argument("--directory", type=Path, default=Path("runs/ingestion"))
        command.add_argument("--artifact-uri", help="Original URI for a single input")
        command.add_argument("--artifact-member", help="Original member path for a single input")
    junit_parser.add_argument("--commit")
    junit_parser.add_argument("--run-id")
    junit_parser.add_argument("--attempt", type=int)
    flare_parser.add_argument("--verified-attempt-one-logs", action="store_true")
    args = parser.parse_args()
    if (args.artifact_uri or args.artifact_member) and len(args.reports) != 1:
        parser.error("--artifact-uri and --artifact-member require a single input")
    if args.artifact_member and not args.artifact_uri:
        parser.error("--artifact-member requires the archive's --artifact-uri")

    adapter = junit if args.format == "junit" else test_flare
    if adapter is junit:
        options = dict(commit=args.commit, run_id=args.run_id, attempt=args.attempt)
    else:
        options = dict(verified_attempt_one_logs=args.verified_attempt_one_logs)

    records = []
    artifacts = {}
    try:
        for report in args.reports:
            data = report.read_bytes()
            try:
                records.extend(adapter.read_report(
                    data, repository=args.repository,
                    artifact_uri=args.artifact_uri or report.resolve().as_uri(),
                    artifact_member=args.artifact_member, **options,
                ))
            except (ValueError, ParseError) as error:
                raise ValueError(f"invalid report {report.name}: {error}") from error
            artifacts[hashlib.sha256(data).hexdigest()] = data
        records = deduplicate(records)
        output = "".join(record.model_dump_json() + "\n" for record in records).encode("utf-8")
        for digest, data in artifacts.items():
            _write(args.directory / "raw" / digest, data)
        target = args.directory / "normalized" / f"{args.format}.jsonl"
        _write(target, output)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    counts = Counter(record.outcome for record in records)
    summary = ", ".join(f"{key}={counts[key]}" for key in sorted(counts))
    print(f"Wrote {len(records)} observations to {target}" + (f" ({summary})" if counts else ""))


if __name__ == "__main__":
    main()
