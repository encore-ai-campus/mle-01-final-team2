"""필수 서류 보관함의 반년 갱신 알림(2026-12-29 멘토링, 팀 검토 전). tools/send_alerts.py가 쓴다.

- 서류의 실제 발급일은 모른다. 올린 날로 어림하고, 메일에도 '올린 지'라고 쓴다
- 종류별로 가장 최근에 올린 파일만 본다. 새로 올리면 그 종류의 알림은 저절로 멈춘다
- 올린 지 RENEW_DAYS(약 반년)가 지날 때마다 한 번 알린다. 발송 기록 ID에 올린 날과 몇 번째인지를 넣어 두 번 보내지 않는다
- 다시 발급받을 일이 없는 종류(사업계획서·신분증)와 종류를 정하지 않은 파일은 알리지 않는다
- 파일 이름은 읽지도 메일에 넣지도 않는다. 서류 종류와 올린 날만 쓴다
서류 종류 이름은 web/lib/documents.ts DOC_TYPES와 같다(tests/test_doc_reminder.py가 맞춰 본다).
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
BUCKET = "user-documents"
KIND = "DOC_RENEW"
RENEW_DAYS = 182
LIST_LIMIT = 100  # 보관함은 30개까지다(web/components/MyDocuments.tsx)
LABEL = {
    "biz_reg": "사업자등록증", "corp_reg": "법인 등기사항증명서", "national_tax": "국세 납세증명서", "local_tax": "지방세 납세증명서",
    "financial": "재무제표", "vat": "부가세 과세표준증명", "sme_cert": "중소기업확인서", "venture_cert": "벤처기업확인서",
    "startup_cert": "창업기업확인서", "women_cert": "여성기업확인서", "insurance": "4대보험 가입자 명부", "resident": "주민등록등·초본",
}
_KEY = re.compile(r"^\d+\.([a-z_]+)-")


def doc_id(kind: str, uploaded: date, nth: int) -> str:
    return f"DOC:{kind}:{uploaded:%Y%m%d}:{nth}"


def label_of(did: str) -> str | None:
    """발송 기록 ID → 서류 이름. 서류 알림이 아니면 None."""
    parts = did.split(":")
    return LABEL.get(parts[1], "서류") if len(parts) == 4 and parts[0] == "DOC" else None


def due(files: Iterable[Mapping], today: date) -> list[dict]:
    """보관함 파일 목록(Storage 응답) → 지금 갱신을 알릴 서류. 오래된 것부터."""
    latest: dict[str, date] = {}
    for f in files:
        m = _KEY.match(str(f.get("name") or ""))
        if not m or m.group(1) not in LABEL or not f.get("created_at"):
            continue
        try:
            at = datetime.fromisoformat(str(f["created_at"]).replace("Z", "+00:00")).astimezone(KST).date()
        except ValueError:
            continue
        latest[m.group(1)] = max(at, latest.get(m.group(1), at))
    out = [{"notice_id": doc_id(k, at, days // RENEW_DAYS), "title": LABEL[k], "uploaded": at.isoformat(), "days": days}
           for k, at in latest.items() if (days := (today - at).days) >= RENEW_DAYS]
    return sorted(out, key=lambda d: (-d["days"], d["title"]))


def fetch(http, base: str, key: str, uids: Iterable[str]) -> dict[str, list[dict]]:
    """서류 알림을 켠 사용자의 보관함 파일 목록. 한 사람의 조회 실패로 메일 전체를 멈추지 않는다(그 사람만 다음 실행으로)."""
    out: dict[str, list[dict]] = {}
    for uid in uids:
        try:
            r = http.post(f"{base}/storage/v1/object/list/{BUCKET}", headers={"apikey": key, "Authorization": f"Bearer {key}"},
                          json={"prefix": uid, "limit": LIST_LIMIT, "offset": 0, "sortBy": {"column": "created_at", "order": "desc"}})
            if r.status_code != 200:
                raise RuntimeError(f"storage list HTTP {r.status_code}")
            out[uid] = [f for f in r.json() if f.get("id")]
        except Exception as e:  # noqa: BLE001
            print(f"서류 목록 조회 실패 1명: {type(e).__name__}")
    return out
