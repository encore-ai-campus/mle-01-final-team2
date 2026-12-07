"""Run sidecar diagnostics on an explicitly selected set of notices."""
from __future__ import annotations

import argparse
from pathlib import Path

from tools.condition_extraction_diagnostics import diagnose_rows, write_diagnostics
from tools.extract_condition_candidates import INPUT, ROOT, read

DEFAULT_REFERENCES = ROOT / "data/condition_inputs/v1/20261125/candidate_refs.jsonl"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notice-id", action="append", required=True)
    parser.add_argument("--input", type=Path, default=INPUT)
    parser.add_argument("--references", type=Path, default=DEFAULT_REFERENCES)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    wanted = set(args.notice_id)
    rows = [r for r in read(args.input) if r["notice_id"] in wanted]
    present = {r["notice_id"] for r in rows}
    missing = wanted - present
    if missing:
        parser.error("notice IDs absent from extraction input: " + ", ".join(sorted(missing)))
    references = [r for r in read(args.references) if r["notice_id"] in wanted]
    diagnostics, _ = diagnose_rows(rows, references, root=ROOT)
    jsonl, summary = write_diagnostics(diagnostics, args.output_dir)
    print(f"diagnostic notices={len(diagnostics)}; outputs={jsonl}, {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
