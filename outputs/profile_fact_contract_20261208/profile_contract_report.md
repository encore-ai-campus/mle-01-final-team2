# 1-4B Profile Fact Contract Report

## Summary

Added an optional, typed profile fact envelope to the existing eligibility request schema. The legacy `ApplicantProfile` fields and evaluator `Profile` contract remain intact: the new envelope is explicitly excluded at the boundary to the evaluator until a later phase implements fact lookup and condition binding. No v4 conditions are newly counted as executable.

The v4 artifacts contain 393 active atomic candidates and 20 notice logic rows. Traversing all `application_root` references finds 254 unique condition IDs. Of these, 187 have a reproducible development blocker after excluding source-insufficient and manual-assessment items; 120 of the 187 carry `PROFILE_FACT_CONTRACT_MISSING`. All 120 have mapping rows and source evidence coordinates. The task's broader 195 application-related blocker denominator was not materialized as a separate ID list in the supplied v4 outputs, so it is recorded as the requested scope but cannot be independently enumerated from those files.

## Counts and candidate selection

- Requested broader application-related development blocker scope: 195 (as supplied in the task; its exact ID set is absent from v4 artifacts).
- Verified application-root development blockers: 187.
- Profile fact contract mapping rows: 120.
- Selected P0/P1 candidate groups: 89 conditions across 10 shared fact groups.
- P2 groups mapped for traceability and deferred: 22 conditions.
- Manual or case-specific conditions held: 9 (7 manual-assessment and 2 condition-specific mappings).
- Additional conditions made executable by this input contract: 0.
- Primary blocker split within the 187 application-root development blockers: 120 profile-contract, 35 unsupported field/operator/unit, 21 scope mapping, and 11 certificate validity. These are mutually exclusive primary blocker assignments; conditions can have secondary blockers too.

P0 candidates cover operating status, tax arrears, legal form, listing status, industry code, and notice-bound track selection. P1 candidates cover business site objects, certification records, succession intent, research organizations, workforce facts, and other explicitly future-facing intent. P2 export, credit, insurance, support-history, and administrative-history groups remain deferred. Evidence presence means a source coordinate was carried into the mapping; it does not prove the applicant fact or resolve an external legal definition.

## Contract semantics

`ApplicantProfile.fact_contract` is optional and additive:

- Missing `fact_contract` means a legacy request or no contract supplied.
- Inside a supplied contract, `facts: null` means the list was not supplied; `facts: []` means a confirmed empty list.
- `state` distinguishes `MISSING`, `NOT_APPLICABLE`, `PROVIDED`, `CONFLICT`, `INVALID`, and `AS_OF_UNKNOWN`.
- `PROVIDED` accepts explicit `false` and `[]`; it rejects `null`. Unknown/missing values are never coerced to false, zero, or empty.
- Facts can carry object identity/type, notice, track, unit, code system, issuer, as-of date, validity dates, and source.
- Site facts require a typed object identity. Different sites cannot be joined by the contract lookup. Certificate facts require an issuer, and date ranges are checked.
- Operating status, listing status, and succession intent have closed value sets. Tax arrears require an explicit boolean. Industry codes require a code system. Units are restricted to KRW, USD, MONTH, YEAR, DAY, M2, PERSON, and PERCENT.
- Track selections are notice-bound records. `ProfileFactContract.validate_track_catalog()` rejects IDs absent from an explicitly supplied notice-specific catalog; there is no cross-notice fallback. The live evaluator does not yet supply/use a track catalog, so track execution remains deferred to 1-4C.

Current facts are not evaluated by `evaluator.py`. Existing profile business type, certification, SME, company-size, and age meanings remain unchanged; no legacy field is used to infer a new fact. The API keeps the fact contract serializable, but the current evaluator conversion excludes it to avoid accidental auto-verdicts.

## Safety follow-up

- Fixed validation order so malformed ASTs are checked before calling the tree evaluator. Empty NOT, NOT with two children, and unary AND fixtures now return UNKNOWN rather than raising or partially evaluating.
- Added a direct assertion that R8 context conflicts make the final returned condition objects UNKNOWN, matching requirement status.
- R2 assumed-relation policy and R7 body-priority scope policy remain `PENDING_TEAM_AGREEMENT`; they were not silently resolved in this phase.
- Actual body-priority evaluation integration and runtime track evaluation are recorded in `remaining_profile_blockers.jsonl` for 1-4C.

## Validation

- Latest targeted checks covering profile facts, R1-R8, send-alerts profile conversion, and API compatibility: 89 passed, 61 subtests passed.
- Full repository suite: 1,679 passed, 36 skipped, 446 subtests passed, 1 failed. The sole failure is the known unrelated LF-vs-CRLF byte comparison in `tools/test_silver_v2_and_synthetic.py::WriteSftTests::test_default_file_unchanged_and_extra_appended`.
- v4 artifact manifest hash mismatches: 0.
- All 161 evidence coordinates associated with the 120 mapped conditions matched their exact excerpts in restored `input_chunks.jsonl`; quote mismatches: 0.
- Protected `data/` files changed: 0.
- N02/N08 HOLD: preserved. N17-C05 official Gold: still blocked. SOURCE_INSUFFICIENT conditions: not promoted.
- Official Gold, evaluation datasets, v4-wide operational application, and final scoring were not changed or run.

## Input provenance

`input_hashes.json` records SHA-256 for the v4 candidate files, readiness/blocker reports, restored source chunks, API/evaluator/bridge code, and the 1-4A follow-up report and regression record. `build_profile_contract_artifacts.py` regenerates the condition mapping, catalog, priority table, coverage counts, and blocker list without modifying its inputs.
