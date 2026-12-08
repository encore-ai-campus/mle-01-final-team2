"""사용자가 올린 신청 양식(HWP·HWPX·PDF·DOCX)에서 채울 항목을 뽑는다(명세 D-04, 2026-12-08 사용자 결정).

공고 첨부에 양식이 없거나(K-Startup은 첨부를 모으지 않는다) 읽지 못한 공고용. 공고 첨부 양식과 같은 추출기(tools/extract_form_fields.py)와
같은 리더(kordoc)를 쓴다. 파일은 임시 폴더에서 읽고 바로 지운다. 서버에 저장하지 않는다(저장은 D-01 작업 문서가 생긴 뒤).
- 형식: 확장자와 파일 첫 바이트(매직 넘버)가 맞아야 받는다. 배포용(복사 방지) 문서는 kordoc이 읽지 못하므로 FAILED로 돌려준다
- OCR은 쓰지 않는다(느리고, 스캔 양식은 항목을 뽑기 어렵다). 글자가 없으면 '읽지 못함'으로 돌려준다
- 파일 안의 문장은 자료일 뿐이다. 항목 이름이 모델에 갈 때도 지시로 따르지 않게 프롬프트에 적혀 있다
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

log = logging.getLogger("jiwongak.form_upload")

FORMATS = {"hwp": b"\xd0\xcf\x11\xe0", "hwpx": b"PK\x03\x04", "docx": b"PK\x03\x04", "pdf": b"%PDF"}
DRAFT_TYPES = ("APPLICATION", "BUSINESS_PLAN")


class UploadError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def check_file(name: str, data: bytes) -> str:
    """확장자(소문자)를 돌려준다. 형식이 맞지 않으면 UploadError."""
    ext = Path(name or "").suffix.lower().lstrip(".")
    if ext not in FORMATS:
        raise UploadError("UNSUPPORTED_FORMAT", "HWP·HWPX·PDF·DOCX 파일만 올릴 수 있습니다.")
    if not data:
        raise UploadError("EMPTY_FILE", "빈 파일입니다.")
    if not data.startswith(FORMATS[ext]):
        raise UploadError("FORMAT_MISMATCH", "파일 내용이 확장자와 맞지 않습니다.")
    return ext


def read_markdown(data: bytes, ext: str, timeout: int = 90) -> str | None:
    """kordoc으로 읽은 마크다운. kordoc이 없거나 읽지 못하면 None."""
    import shutil
    import tempfile

    from tools import kordoc_extract as kx

    if not kx.find_kordoc():
        raise UploadError("READER_UNAVAILABLE", "양식을 읽는 도구가 서버에 없습니다. 관리자에게 알려 주세요.")
    tmp = Path(tempfile.mkdtemp(prefix="form_upload_"))
    try:
        f = tmp / f"form.{ext}"
        f.write_bytes(data)
        res = kx.run_batch([f], ocr=False, timeout=timeout) or {}
        text = (res.get(f.name) or {}).get("text") or ""
        return text if text.strip() else None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def parse_upload(name: str, data: bytes, notice_id: str) -> dict:
    """올린 파일 → {status, forms:[FormStore와 같은 모양], required_documents}. 신청서·사업계획서 부분만 forms에 넣는다."""
    from tools.extract_form_fields import extract_fields

    ext = check_file(name, data)
    md = read_markdown(data, ext)
    if not md:
        return {"status": "FAILED", "forms": [], "required_documents": [],
                "message": "양식에서 글자를 읽지 못했습니다(스캔 이미지·복사 방지 문서일 수 있습니다). HWP·HWPX 원본을 올려 주세요."}
    parsed = extract_fields(md)
    digest = hashlib.sha256(data).hexdigest()[:12]
    forms = []
    for p in parsed["parts"]:
        dtype = p["doc_type"]
        if dtype == "OTHER" and p["fields"] and len(parsed["parts"]) == 1:
            dtype = "APPLICATION"  # 서식이 하나뿐이고 제목으로 종류를 못 정하면 사용자가 올린 뜻대로 신청서로 본다
        if dtype not in DRAFT_TYPES or not p["fields"]:
            continue
        forms.append({"form_id": f"UPLOAD:{digest}:p{p['part']}", "notice_id": notice_id, "name": p["title"] or Path(name).stem,
                      "file_name": Path(name).name[:120], "document_type": dtype, "format": ext.upper(), "source": "USER_UPLOAD",
                      "fields": p["fields"], "fields_detected": len(p["fields"]), "required_docs": parsed["required_docs"]})
    status = "PARSED" if forms else "NO_FIELDS"
    out = {"status": status, "forms": forms, "required_documents": parsed["required_docs"]}
    if not forms:
        out["message"] = "신청서·사업계획서 항목을 찾지 못했습니다. 다른 파일이거나 표가 아주 복잡한 양식일 수 있습니다."
    return out
