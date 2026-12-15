# Condition extraction diagnostic metrics v1

These offline diagnostics supplement the frozen Metric Contract v2 and the
existing v1.1 strict micro evaluator. They do not change either contract or
the underlying gold data.

## Denominators and interpretation

- JSON parse success: PASS / (PASS + FAIL). Empty, API, truncation, and legacy
  responses without an observed parse result are not in this observed-case
  denominator. The observed count is reported.
- Schema validation success: PASS / (PASS + FAIL), among responses where the
  schema check was observed. Unobserved legacy cases are excluded and counted
  separately by the observed count.
- Output truncation: truncated scheduled cases / all scheduled cases. If legacy
  telemetry does not establish the truncation state for every case, report
  NOT_MEASURED rather than treating missing values as false.
- Final technical failure types: one final failure type per scheduled case;
  each type rate uses all scheduled cases. Per-attempt failure rates use total
  provider attempts and count recorded failed attempts, including recovered
  retries. A single case may therefore appear in multiple attempt types.
- Overall Precision, Recall, and F1: existing v1.1 strict micro TP/FP/FN over
  every supplied gold case. Missing or failed outputs remain missing
  predictions and therefore preserve false negatives; cases are never removed.
- Valid-response Precision, Recall, and F1: the same strict micro matcher,
  restricted to cases with observed JSON parse PASS and schema PASS. This is a
  conditional diagnostic and does not replace the overall score.
- Field, operator, and value accuracy: correct values / compared known gold
  values, only across existing one-to-one FULL or PARTIAL v1.1 aligned pairs.
  Unknown gold fields and unaligned conditions are not in this diagnostic
  denominator; their effect remains in overall strict F1.
- Ungrounded condition rate: proposals whose evidence is absent from source /
  schema-valid proposed conditions. It is NOT_MEASURED when no such proposals
  have evidence checks.
- Empty-condition accuracy: correctly predicted empty versus non-empty / valid,
  non-abstaining outcomes with a measured condition count. Abstentions and
  technical failures are excluded here, while remaining in overall strict F1.
- AND/OR accuracy: exact canonical group matches / gold AND/OR groups, using
  the existing v1.1 logic comparison. No gold groups means NOT_MEASURED.
- Unavailable or unobserved metrics are null with an explicit status, never 0.

failure_type identifies the final technical outcome; attempt_failure_types
retains failures from retries. outcome_type distinguishes a valid empty result,
returned conditions, abstention, post-schema error, and technical failure.
These are supplemental execution diagnostics and do not redefine Metric
Contract v2's official condition-outcome metrics.

## Offline reaggregation

Run against saved artifacts only:

    python -m tools.condition_extraction_diagnostics --gold-conditions GOLD.jsonl --conditions CONDITIONS.jsonl --execution per_notice_execution.jsonl --output diagnostics.json

Add --gold-logic GOLD_LOGIC.jsonl --logic notice_condition_sets.jsonl when both
saved logic inputs exist. Inputs are read-only. Execution rows must cover the
supplied gold case IDs exactly; unrelated predictions are rejected.

Saved five-case smoke outputs can be reaggregated only when provider/model,
evaluation commit, and unchanged data version are identifiable. The
qwen35-v3-r16 output artifact is suitable for a small supplemental offline
reaggregation against eval20_gold_v12 v1.2. It was originally marked UNSCORED;
the diagnostic reaggregation does not replace that original report or turn a
five-case smoke result into an official model score. A later 15-case artifact
whose extraction calls failed before reaching a provider is not an extraction
result and must not be combined with the earlier outputs.

## RunPod follow-up comparison plan

Keep the current prompt, generation defaults, schemas, and gold data frozen.
When the internal RunPod endpoint is available, run sequentially against the
same five condition-extraction smoke cases with the same provider/model,
temperature, thinking setting, source excerpts, and evaluation commit:

1. Baseline prompt with inline JSON Schema at max output tokens 800.
2. Candidate with only duplicated untrusted-input/JSON instructions removed,
   at 800. Retain safety definitions, evidence requirements, and all source text.
3. Native JSON Schema request with the unchanged schema and concise prompt, at
   800. Confirm provider support; do not treat a fallback as a successful run.
4. For the best-supported prompt mode, compare output limits 800, 1200, and
   1600 across the same five cases. Run every arm serially and record finish
   reason, truncation, JSON parse, schema validation, strict overall F1, valid
   response F1, evidence grounding, empty-condition accuracy, field/operator/
   value accuracy, logic accuracy, latency, and token usage.

Record the actual provider/model, evaluation commit, data manifest and SHA-256,
prompt/schema hashes, output mode, generation settings, and per-case telemetry
for every arm. The saved 800-token run provides historical context, but rerun
the baseline in the same comparison session if the server's model revision
cannot be confirmed unchanged. Do not select a candidate based on token savings
alone: preserve strict overall F1 and inspect evidence, condition coverage, and
logic errors. These five cases remain a smoke comparison, not a general
performance claim.
