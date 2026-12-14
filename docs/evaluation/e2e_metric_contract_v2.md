# E2E Metric Contract v2

v2 is additive. The v1 schema and reason-code behavior remain supported. The
integrated CLI reports `e2e-evaluation-report-v1` metrics for v2 cases and keeps
each metric separate; there is no composite score.

```powershell
$env:LANGFUSE_ENABLED = '0'
.venv\Scripts\python.exe tools\evaluate_metric_contract.py tests\fixtures\evaluation\metric_contract_synthetic_v2.json
```

Use `--out <path>` to persist a deterministic JSON report. The evaluator reads
only the supplied contract. It does not invoke the verdict engine, retrieval
stack, database, LLM or remote service.

## Condition outcomes

Condition records use `(notice_id, track_id, profile_id, condition_id)` plus a
status (`PASS`, `FAIL`, `UNKNOWN`, `HOLD`) and optional `attribute_type`. Same
IDs pair only within the same context. Different IDs count as an omission and
an extra unless a one-to-one `condition_alignment` carries `approval_status:
APPROVED` and a nonempty `alignment_id`; every mapped endpoint must exist in
the corresponding reference and prediction sets. No guessed mapping is made.

Accuracy and the state confusion matrix use matched labelled pairs. Missing
reference conditions and extra predictions are reported separately. An
execution failure or failed condition search is never silently changed to
`UNKNOWN`; `NOT_FOUND`, `FAILED`, and `NOT_RUN` remain separate case statuses.
Reference UNKNOWN recall includes missing predictions in its denominator.
False UNKNOWN rate is measured over matched reference PASS/FAIL outcomes.
Unsafe `FAIL -> PASS` predictions are counted separately.

## Retrieval

`tools/retrieval_eval.metrics` remains the source for judged-document Recall,
fixed-K Precision, and nDCG semantics. Unjudged documents are skipped in
ranked judged lists. Query-level values are macro-averaged, matching the
existing evaluator. Hit@K and MRR use the same judged ranked list. Precision@K
uses fixed K even when fewer results are returned. A failed search is represented
as an empty list and remains in the denominator whenever qrels contain judged
items. Queries with missing qrels are listed as unscored; qrels with no positive
relevant target remain in Hit/Precision but have undefined Recall/MRR/nDCG.
Duplicate result IDs keep their first rank and are counted.

Final verdict and reason-code metrics exclude cases where the evaluation itself
failed or is marked `UNSCORABLE`; the report counts those failures separately.
Retrieval failure alone does not drop a case from retrieval metrics.

## Citation

ID validity is checked against `known_citation_ids` when supplied, otherwise
against search results. Search-result presence is reported separately. Approved
reference Citation precision/recall and required-evidence omission are computed
only where `reference_citation_status` is `APPROVED` and the reference ID set
is nonempty. Missing, null, empty or unreviewed reference sets do not remove
structural validation. Decisions with no Citation present
in the search result set are reported separately; when retrieval fails,
Citation grounding is uncheckable and excluded from that denominator.

Citation identity metrics do not score claim-level faithfulness. Existing
`rag_embed_compare.py` and CRAG answer metrics remain separate and are not
collapsed into this report.

## Official evaluation gate

Only the contract CLI has an `official` mode, and it requires contract v2 so an
official run cannot bypass condition, retrieval and Citation metrics using a
v1 payload. It also requires a reviewed manifest,
hash-matched frozen dataset bytes, and a hash-matched approval JSON artifact.
The approval artifact must itself state `APPROVED`, `review_complete: true`,
`HUMAN_REVIEW_COMPLETE`, the dataset ID/hash, and a digest of the exact reference
fields in the case records. A manifest-only status change, dataset ID/hash
change, or changed reference label therefore fails. The evaluator reports
`official_evaluation: true` only after these checks pass. Legacy tools retain
their prior development/diagnostic interfaces and do not emit an official
integrated report.

The repository does not currently define a digital signature or immutable
approval registry. The hash chain detects accidental or one-file changes; a
trusted approval signer/registry would be needed to defend against coordinated
rewrites of the manifest, approval artifact and dataset by the same actor.

CI tool tests set `LANGFUSE_ENABLED=0`. Local tests and evaluations can use the
same environment variable; production defaults are unchanged.
