"""파이프라인 운영 알림(관리자 메일). 실패·부분 실패(degraded)를 바로 알린다(2026-12-04 사용자 결정, 팀 검토 전).

- 새 AWS 자원은 쓰지 않는다. 알림 메일(tools/send_alerts.py)과 같은 SES 보내는 주소(ALERT_EMAIL_FROM)·AWS_REGION·
  서버 역할 자격 증명(boto3 기본 방식)으로 보낸다
- 받는 주소는 `PIPELINE_ALERT_TO`(쉼표로 여러 개). 없거나 보내는 주소가 없으면 보내지 않고 로그만 남긴다("skip")
- 본문에는 상태·건수·단계 이름만 넣는다. 키·주소·공고 원문·사용자 정보는 넣지 않는다. 받는 주소도 출력하지 않는다
- 보내기에 실패해도 예외를 올리지 않는다(파이프라인 결과를 바꾸지 않는다)

사용(deploy/aws/pipeline.sh가 API 확인 실패 때 쓴다)
  python -m tools.pipeline.notify --subject "제목" --body "본문"
"""
from __future__ import annotations

import argparse
import os
from collections.abc import Mapping
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _env() -> dict:
    try:
        from dotenv import dotenv_values

        base = dict(dotenv_values(REPO / ".env")) if (REPO / ".env").exists() else {}
    except ImportError:
        base = {}
    return {**base, **os.environ}


def recipients(env: Mapping[str, str | None]) -> list[str]:
    return [x.strip() for x in (env.get("PIPELINE_ALERT_TO") or "").split(",") if x.strip()]


def send_alert(subject: str, body: str, env: Mapping[str, str | None] | None = None) -> str:
    """관리자에게 글자 메일 한 통. 결과: "sent" / "skip"(설정 없음) / "error:<종류>"."""
    env = _env() if env is None else env
    to, sender = recipients(env), (env.get("ALERT_EMAIL_FROM") or "").strip()
    if not to or not sender:
        return "skip"
    try:
        import boto3

        ses = boto3.client("sesv2", region_name=(env.get("AWS_REGION") or "ap-northeast-2").strip())
        ses.send_email(FromEmailAddress=sender, Destination={"ToAddresses": to},
                       Content={"Simple": {"Subject": {"Data": subject[:200], "Charset": "UTF-8"},
                                           "Body": {"Text": {"Data": body, "Charset": "UTF-8"}}}})
        return "sent"
    except Exception as e:  # noqa: BLE001 — 알림 실패로 파이프라인 결과를 바꾸지 않는다
        return f"error:{type(e).__name__}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="파이프라인 운영 알림(관리자 메일)")
    ap.add_argument("--subject", required=True)
    ap.add_argument("--body", default="")
    a = ap.parse_args(argv)
    r = send_alert(a.subject, a.body)
    print(f"알림: {r}" + (" (PIPELINE_ALERT_TO·ALERT_EMAIL_FROM 없음, 로그만 남김)" if r == "skip" else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
