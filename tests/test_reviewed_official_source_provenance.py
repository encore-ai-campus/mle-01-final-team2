import hashlib
import json

import pytest

from tools.graphrag.source_provenance import (
    locate_whitespace_equivalent,
    normalize_whitespace_with_offsets,
    validate_official_source_review,
)


def _sample_review(tmp_path):
    detail_url = "https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do?pblancId=PBLN_000000000999999"
    attachment_url = "https://www.bizinfo.go.kr/cmm/fms/fileDown.do?file=1"
    raw = b"official attachment bytes"
    extraction = [{"page": 1, "text": "Approved source sentence."}]
    text = extraction[0]["text"]
    (tmp_path / "official.hwp").write_bytes(raw)
    extracted_bytes = json.dumps(extraction, ensure_ascii=False).encode("utf-8")
    (tmp_path / "official.json").write_bytes(extracted_bytes)
    manifest = [
        {"notice": "N99", "kind": "DETAIL", "document_id": "DETAIL-99", "url": detail_url},
        {"notice": "N99", "kind": "ATTACHMENT", "document_id": "ATT-99", "url": attachment_url,
         "file": "official.hwp", "sha256": hashlib.sha256(raw).hexdigest(), "text_file": "official.json"},
    ]
    manifest_bytes = json.dumps(manifest).encode("utf-8")
    (tmp_path / "manifest.json").write_bytes(manifest_bytes)
    return {
        "notice_id": "BIZINFO:PBLN_000000000999999", "source_system": "BIZINFO", "title": "Sample",
        "detail_url": detail_url,
        "source_manifest": {"path": "manifest.json", "sha256": hashlib.sha256(manifest_bytes).hexdigest()},
        "source_artifacts": [{
            "document_id": "ATT-99", "notice_id": "BIZINFO:PBLN_000000000999999", "notice_label": "N99",
            "official_detail_url": detail_url, "url": attachment_url, "path": "official.hwp",
            "sha256": hashlib.sha256(raw).hexdigest(), "manifest_file": "official.hwp",
            "text_path": "official.json", "manifest_text_file": "official.json",
            "text_file_sha256": hashlib.sha256(extracted_bytes).hexdigest(),
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }],
        "gold_conditions": [{
            "review_status": "VERIFIED", "raw_text": text,
            "source_artifact_ref": {"document_id": "ATT-99", "start_char": 0, "end_char": len(text),
                                    "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()},
        }],
        "missed_condition_candidates": [],
    }


def test_valid_attachment_is_verified_separately_from_summary(tmp_path):
    row = _sample_review(tmp_path)
    result = validate_official_source_review(row, root=tmp_path)
    assert result["valid"] is True
    assert result["citation_count"] == 1


@pytest.mark.parametrize("mutation", ["artifact", "extraction", "manifest", "notice", "url", "host", "citation", "attachment_id"])
def test_attachment_mutation_or_source_or_citation_mismatch_is_blocked(tmp_path, mutation):
    row = _sample_review(tmp_path)
    if mutation == "artifact":
        (tmp_path / "official.hwp").write_bytes(b"modified official attachment")
    elif mutation == "extraction":
        (tmp_path / "official.json").write_text('[{"text":"changed extraction"}]', encoding="utf-8")
    elif mutation == "manifest":
        row["source_manifest"]["sha256"] = "0" * 64
    elif mutation == "notice":
        row["notice_id"] = "BIZINFO:PBLN_000000000999998"
    elif mutation == "url":
        row["source_artifacts"][0]["official_detail_url"] = "https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do?pblancId=PBLN_000000000000001"
    elif mutation == "host":
        row["source_artifacts"][0]["url"] = "https://untrusted.example/attachment.hwp"
    elif mutation == "citation":
        row["gold_conditions"][0]["source_artifact_ref"]["start_char"] = 1
    elif mutation == "attachment_id":
        row["source_artifacts"][0]["url"] = row["source_artifacts"][0]["url"].replace("file=1", "file=2")
    result = validate_official_source_review(row, root=tmp_path)
    assert result["valid"] is False


@pytest.mark.parametrize("token_value", [None, "rotated-short-lived-token"])
def test_download_token_removal_or_rotation_preserves_stable_attachment_identity(tmp_path, token_value):
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    row = _sample_review(tmp_path)
    original = row["source_artifacts"][0]["url"]
    parsed = urlsplit(original)
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
             if key != "downloadToken"]
    if token_value is not None:
        query.append(("downloadToken", token_value))
    row["source_artifacts"][0]["url"] = urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment)
    )

    result = validate_official_source_review(row, root=tmp_path)

    assert result["valid"] is True


def test_detail_page_url_cannot_substitute_for_attachment_locator(tmp_path):
    row = _sample_review(tmp_path)
    row["source_artifacts"][0]["url"] = row["detail_url"]

    result = validate_official_source_review(row, root=tmp_path)

    assert result["valid"] is False
    assert result["reason"] == "manifest attachment locator mismatch"


def test_whitespace_normalized_quote_maps_back_to_exact_original_span():
    original = "승인 문구\r\n  이어지는 문장"
    quote = "승인 문구 이어지는 문장"
    start, end = locate_whitespace_equivalent(original, quote)
    normalized, offsets = normalize_whitespace_with_offsets(original)

    assert normalized == quote
    assert offsets[start][0] == start
    assert original[start:end] == "승인 문구\r\n  이어지는 문장"


def test_whitespace_normalization_rejects_ambiguous_quote():
    assert locate_whitespace_equivalent("같은 문구\n같은 문구", "같은 문구") is None


def test_attachment_citation_accepts_whitespace_only_extraction_difference(tmp_path):
    row = _sample_review(tmp_path)
    row["gold_conditions"][0]["raw_text"] = "Approved\nsource   sentence."

    result = validate_official_source_review(row, root=tmp_path)

    assert result["valid"] is True
    assert result["citation_count"] == 1


def test_attachment_citation_still_blocks_content_mismatch(tmp_path):
    row = _sample_review(tmp_path)
    row["gold_conditions"][0]["raw_text"] = "Approved altered sentence."

    result = validate_official_source_review(row, root=tmp_path)

    assert result["valid"] is False


def test_verified_attachment_review_is_not_rejected_for_a_different_summary_fingerprint(tmp_path):
    from tools.graphrag.gold_bridge import attach

    row = _sample_review(tmp_path)
    provenance = validate_official_source_review(row, root=tmp_path)
    notice_id = row["notice_id"]
    gold = {notice_id: {"requirements": [], "review": {
        "source_sha256": "reviewed-summary-fingerprint",
        "reviewed_at": "2026-12-17T17:25:00+09:00",
        "source_validation_mode": "OFFICIAL_ATTACHMENT",
        "source_provenance": provenance,
        "whole_notice_complete": False,
    }}}
    notice = {"notice_id": notice_id, "eligibility_sha256": "current-summary-fingerprint",
              "text_requirements": "unparsed"}

    assert attach([notice], gold) == 1
    assert "review_stale" not in notice
    assert notice["text_requirements"] == "partially_reviewed"
    assert gold[notice_id]["review"]["summary_matches_review_text"] is False
    assert gold[notice_id]["review"]["summary_sha256_at_load"] == "current-summary-fingerprint"


def test_committed_service_reviews_keep_the_attachment_locator():
    """토큰을 지우다가 첨부 주소까지 상세 페이지 주소로 바꾸면 원문 파일이 있어도 검증이 막힌다(2026-12-24)."""
    from tools.run_service_reviewed_queue_eval import REVIEW_ROOT

    path = REVIEW_ROOT / "service" / "reviewed_condition_gold.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    artifacts = [(row, artifact) for row in rows for artifact in row.get("source_artifacts") or []]

    assert artifacts
    for row, artifact in artifacts:
        assert artifact["url"] != row["detail_url"], artifact["document_id"]
        assert "downloadToken" not in artifact["url"], artifact["document_id"]


def test_server_owned_review_files_are_not_edited_in_git():
    """운영 서버가 이 파일들을 실제 검수 결과로 바꿔 쓴다. 저장소에서 고치면 배포가 멈추고, 억지로 덮으면 운영 검수가 사라진다(2026-12-24)."""
    from tools.graphrag.gold_bridge import SERVICE_ROOT

    want = {
        "ingest_report.json": "751e129c03c677b0a46da45d0f4f2de42f75d42187c5d29e0c9630a144c02007",
        "reviewed_condition_gold.jsonl": "29113e580b3036ccbdd335fb8a8c5309762c2c358bf81dbdf5f748b412fd7792",
        "reviewed_logic_gold.jsonl": "f04bf9de962fb0709b80a9560e20a6e1189b1d3cdcbc8b02492f88c30af33141",
    }
    got = {name: hashlib.sha256((SERVICE_ROOT / "service" / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest() for name in want}
    assert got == want
