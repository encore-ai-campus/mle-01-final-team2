"""Fail-closed verification for human-reviewed official attachment evidence.

The service summary and an official attachment are distinct source objects. A
review may use the attachment only when the archived manifest, notice identity,
official locator, document bytes, extracted text, and every cited span agree.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qsl, parse_qs, urlparse


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _root() -> Path:
    return Path(__file__).resolve().parents[2]


def _safe_file(root: Path, relative: str) -> Path | None:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        return None
    resolved = (root / relative).resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError:
        return None
    return resolved if resolved.is_file() else None


def _text_values(value) -> list[str]:
    out: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "text" and isinstance(item, str):
                out.append(item)
            elif isinstance(item, (dict, list)):
                out.extend(_text_values(item))
    elif isinstance(value, list):
        for item in value:
            out.extend(_text_values(item))
    return out


def normalize_whitespace_with_offsets(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Collapse whitespace while retaining each normalized character's source span."""
    normalized: list[str] = []
    offsets: list[tuple[int, int]] = []
    i = 0
    while i < len(text):
        if text[i].isspace():
            j = i + 1
            while j < len(text) and text[j].isspace():
                j += 1
            normalized.append(" ")
            offsets.append((i, j))
            i = j
        else:
            normalized.append(text[i])
            offsets.append((i, i + 1))
            i += 1
    return "".join(normalized), offsets


def locate_whitespace_equivalent(source: str, quote: str) -> tuple[int, int] | None:
    """Map a uniquely matching whitespace-normalized quote back to source offsets.

    Only whitespace may differ. Ambiguous or absent matches fail closed.
    Returned offsets always address the unmodified source string.
    """
    normalized_source, offsets = normalize_whitespace_with_offsets(source)
    normalized_quote, _ = normalize_whitespace_with_offsets(quote)
    if not normalized_quote:
        return None
    first = normalized_source.find(normalized_quote)
    if first < 0 or normalized_source.find(normalized_quote, first + 1) >= 0:
        return None
    last = first + len(normalized_quote) - 1
    return offsets[first][0], offsets[last][1]


def _span_matches_quote(source: str, start: int, end: int, quote: str) -> bool:
    if source[start:end] == quote:
        return True
    normalized_source, _ = normalize_whitespace_with_offsets(source[start:end])
    normalized_quote, _ = normalize_whitespace_with_offsets(quote)
    return normalized_source == normalized_quote


def _url_matches_notice(notice_id: str, url: str) -> bool:
    system, sep, source_id = notice_id.partition(":")
    if not sep:
        return False
    query = parse_qs(urlparse(url).query)
    if system == "BIZINFO":
        return query.get("pblancId", [None])[0] == source_id
    if system == "KSTARTUP":
        return query.get("pbancSn", [None])[0] == source_id
    # Do not attach an official-source assertion when this adapter cannot bind
    # the system ID to a source URL.
    return False


def _attachment_locator(url: str) -> tuple | None:
    """Return the stable HTTPS attachment locator, excluding only downloadToken.

    BizInfo download tokens are short-lived credentials. The attachment ID and
    file sequence remain part of the URL and bind the locator to one manifest
    entry. No other query parameter is ignored.
    """
    try:
        parsed = urlparse(url)
        if (parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.fragment):
            return None
        port = parsed.port
    except ValueError:
        return None
    if port == 443:
        port = None
    stable_query = tuple(sorted(
        (key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.casefold() != "downloadtoken"
    ))
    return parsed.scheme.lower(), parsed.hostname.lower().rstrip("."), port, parsed.path, stable_query


def validate_official_source_review(row: dict, root: Path | None = None) -> dict:
    """Validate archived official source provenance and cited spans.

    Returns a compact status object. Missing metadata is not an error for legacy
    summary-based reviews; callers should invoke this only when artifacts exist.
    """
    root = (root or _root()).resolve()
    artifacts = row.get("source_artifacts") or []
    if not artifacts:
        return {"valid": False, "reason": "official source artifacts are missing"}
    manifest_ref = row.get("source_manifest") or {}
    manifest_path = _safe_file(root, manifest_ref.get("path"))
    if manifest_path is None:
        return {"valid": False, "reason": "official source manifest is missing or outside workspace"}
    manifest_bytes = manifest_path.read_bytes()
    if sha256_bytes(manifest_bytes) != manifest_ref.get("sha256"):
        return {"valid": False, "reason": "official source manifest hash mismatch"}
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"valid": False, "reason": "official source manifest is invalid"}
    if not isinstance(manifest, list):
        return {"valid": False, "reason": "official source manifest shape is invalid"}

    notice_id = row.get("notice_id")
    detail_url = row.get("detail_url")
    if not notice_id or not detail_url or not _url_matches_notice(notice_id, detail_url):
        return {"valid": False, "reason": "notice ID does not match the official detail URL"}
    details = [m for m in manifest if m.get("kind") == "DETAIL" and m.get("url") == detail_url]
    if len(details) != 1:
        return {"valid": False, "reason": "official detail source is missing or ambiguous"}
    detail = details[0]
    verified_artifacts: dict[str, dict] = {}
    detail_host = (urlparse(detail_url).hostname or "").lower()
    for artifact in artifacts:
        if artifact.get("notice_id") != notice_id or artifact.get("notice_label") != detail.get("notice"):
            return {"valid": False, "reason": "attachment notice identity mismatch"}
        if artifact.get("official_detail_url") != detail_url:
            return {"valid": False, "reason": "attachment is bound to a different official notice"}
        source_url = artifact.get("url") or ""
        if urlparse(source_url).scheme != "https" or (urlparse(source_url).hostname or "").lower() != detail_host:
            return {"valid": False, "reason": "attachment host differs from the official detail host"}
        entries = [m for m in manifest if m.get("notice") == detail.get("notice")
                   and m.get("kind") == "ATTACHMENT"
                   and m.get("document_id") == artifact.get("document_id")]
        if len(entries) != 1:
            return {"valid": False, "reason": "attachment ID is not uniquely present in the manifest"}
        entry = entries[0]
        for key in ("file", "sha256", "text_file"):
            expected = artifact.get({"file": "manifest_file", "text_file": "manifest_text_file"}.get(key, key))
            if entry.get(key) != expected:
                return {"valid": False, "reason": f"manifest attachment {key} mismatch"}
        if _attachment_locator(artifact.get("url") or "") is None:
            return {"valid": False, "reason": "attachment URL is not a stable HTTPS locator"}
        if _attachment_locator(artifact.get("url") or "") != _attachment_locator(entry.get("url") or ""):
            return {"valid": False, "reason": "manifest attachment locator mismatch"}
        original_path = _safe_file(root, artifact.get("path"))
        if original_path is None or sha256_bytes(original_path.read_bytes()) != artifact.get("sha256"):
            return {"valid": False, "reason": "official attachment bytes changed or are unavailable"}
        text_path = _safe_file(root, artifact.get("text_path"))
        if text_path is None or sha256_bytes(text_path.read_bytes()) != artifact.get("text_file_sha256"):
            return {"valid": False, "reason": "official attachment extraction changed or is unavailable"}
        try:
            extracted = json.loads(text_path.read_text(encoding="utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {"valid": False, "reason": "official attachment extraction is invalid"}
        text = "\n".join(_text_values(extracted))
        if sha256_bytes(text.encode("utf-8")) != artifact.get("text_sha256"):
            return {"valid": False, "reason": "official attachment extracted-text hash mismatch"}
        verified_artifacts[artifact["document_id"]] = {**artifact, "text": text}

    cited = 0
    conditions = row.get("gold_conditions", []) + row.get("missed_condition_candidates", [])
    for condition in conditions:
        if condition.get("review_status") != "VERIFIED":
            continue
        ref = condition.get("source_artifact_ref")
        if not isinstance(ref, dict):
            return {"valid": False, "reason": "verified condition has no attachment citation"}
        artifact = verified_artifacts.get(ref.get("document_id"))
        start, end = ref.get("start_char"), ref.get("end_char")
        if artifact is None or ref.get("text_sha256") != artifact.get("text_sha256"):
            return {"valid": False, "reason": "citation refers to an unverified attachment"}
        text = artifact["text"]
        quote = condition.get("raw_text")
        if (not isinstance(start, int) or not isinstance(end, int) or start < 0 or end <= start
                or end > len(text) or not _span_matches_quote(text, start, end, quote)):
            return {"valid": False, "reason": "attachment citation span does not match the reviewed quote"}
        cited += 1
    if cited == 0:
        return {"valid": False, "reason": "no verified condition cites an attachment"}
    return {"valid": True, "reason": "verified", "artifact_count": len(verified_artifacts),
            "citation_count": cited, "manifest_sha256": manifest_ref["sha256"]}
