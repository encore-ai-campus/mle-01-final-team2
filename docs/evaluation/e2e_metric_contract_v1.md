# E2E Metric Contract v1

This contract links evaluator outputs by `(run_id, case_id)`. It is additive:
existing evaluation scripts retain their inputs and outputs. Producers can
adapt their outputs into `schemas/evaluation/e2e-metric-contract-v1.schema.json`.
This first stage defines storage and guard behavior; retrieval and citation
scoring remain follow-up work.

## Record fields

Each case carries notice, track and profile IDs; optional reference and actual
verdicts; reference and actual reason-code sets; condition status maps; ranked
search result IDs; reference and actual citation IDs; HOLD/UNKNOWN reasons;
and run config plus dataset version/hash in the run envelope. A null reference
means no reviewed label. An empty code list is a valid reviewed empty set.

## Scoring and missingness policy

- Verdict and reason-code scores use only cases with an explicit reference
  label. Unlabelled and unscorable cases are reported separately, never counted
  as correct or incorrect.
- HOLD and UNKNOWN remain explicit outcomes. They are not converted to either
  eligible or ineligible. They may be compared when the reference is labelled.
- Reason codes are literal identifiers. Duplicate codes within a case are
  deduplicated and counted as ignored occurrences. Empty sets are valid. Missing
  code labels are excluded; unknown registry codes are scored literally and
  surfaced for review without inventing or remapping codes.
- Exact set match is exact equality of deduplicated sets. Micro counts pool
  code TP/FP/FN. Macro averages per-code scores over codes occurring in at least
  one labelled reference or prediction. Undefined precision/recall/F1 is zero.
- Case IDs must be unique within a run. A duplicate `(run_id, case_id)` fails
  validation. Search rank must be a positive integer.
- This stage does not score retrieval Hit@K, citation accuracy or condition
  accuracy; it only defines their aligned fields.

## Official evaluation gate

Official mode requires `review_status: APPROVED`, `review_complete: true`,
`approval.mode: HUMAN_REVIEW_COMPLETE`, and SHA-256 verified approval and
frozen dataset artifacts located inside the dataset directory. The approval
JSON binds the dataset ID/hash and canonical reference-record digest; the exact
reference fields scored by the contract must match that digest. A manifest-only
status change, changed data, or changed reference labels fails closed.
Missing or mismatched approval or dataset bytes fail closed.
Synthetic fixtures use `mode: synthetic` and are not official labels.
The gate does not modify or inspect Golden Set contents unless explicitly
passed a manifest path by a caller.

## Compatibility

`tools/e2e_metric_contract.py` and `tools/reason_code_metrics.py` are standalone
adapters. Existing evaluator interfaces and their outputs are unchanged.
