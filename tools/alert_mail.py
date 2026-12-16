"""알림 메일 본문(글자·HTML) 만들기. tools/send_alerts.py가 쓴다(2026-12-03 사용자 결정, 팀 검토 전).

- 메일 프로그램(Gmail·네이버 메일 등)이 CSS 파일·<style>을 지우거나 바꾸므로 표(table)와 인라인 스타일만 쓴다
- 색은 웹(web/app/globals.css)의 밝은 테마 값과 맞춘다. 그림·외부 글꼴·추적 픽셀은 넣지 않는다
- HTML을 못 보는 메일 프로그램을 위해 같은 내용을 글자 본문으로도 보낸다(multipart/alternative)
- 공고 글은 모두 이스케이프한다. 링크는 지원각 공고 상세·공고 목록·알림 설정(마이페이지)·수신 거부(/unsubscribe)만 건다
- 2026-12-08 보강(사용자 결정, 팀 검토 전): 받는 사람 이름 인사(item["name"], 없으면 '회원님'), 카드의 분야 태그·소관 기관,
  맨 아래 '전체 공고 보기' 버튼. 비슷한 서비스의 알림 메일을 참고했다
"""
from __future__ import annotations

from datetime import date
from html import escape

from tools.notice_summary import summary_lines

C = {"bg": "#f7f7f5", "panel": "#ffffff", "text": "#1d1d1b", "muted": "#6b6b66", "line": "#e3e2dd", "accent": "#2f5bd3",
     "chip": "#f0efeb", "bad": "#b42318", "bad_bg": "#fdecea", "warn": "#9a6700", "warn_bg": "#fff4d6", "ok": "#1f7a4d", "ok_bg": "#e7f4ec"}
FONT = "-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR',sans-serif"
FOOT = ("이 메일은 지원각에서 메일 알림을 켜고 동의하셨기 때문에 보냈습니다. 자격 판정은 공고 원문을 기준으로 직접 확인하세요. "
        "알림은 아래 '메일 알림 끄기'(로그인 없이 한 번에) 또는 지원각 마이페이지의 알림 설정에서 끌 수 있습니다.")
SECTIONS = (("DEADLINE", "관심 공고 마감 임박", "관심 공고 마감 임박"), ("NEW_NOTICE", "새로 올라온 공고", "새 공고"))


def days_left(n: dict, today: date) -> int | None:
    try:
        return (date.fromisoformat(n["application_end"][:10]) - today).days if n.get("application_end") else None
    except ValueError:
        return None


def _dday(n: dict, today: date) -> str:
    d = days_left(n, today)
    return "" if d is None else ("오늘 마감" if d == 0 else f"D-{d}")


def maybe_note(n: dict) -> str:
    """다른 지역 사업일 수 있는 공고 표시(send_alerts.plan이 붙인 maybe_region). 없으면 빈 글자."""
    r = n.get("maybe_region")
    return f"{r} 지역 사업일 수 있음(원문 확인)" if r else ""


def who(item: dict) -> str:
    """머리 인사에 쓸 호칭. 이름이 없으면 '회원'(→ '회원님')."""
    return (item.get("name") or "").strip() or "회원"


def subject(item: dict) -> str:
    counts = " · ".join(f"{short} {len(item[k])}건" for k, _, short in SECTIONS if item.get(k))
    name = (item.get("name") or "").strip()
    return f"[지원각] {name}님 맞춤 {counts}" if name else f"[지원각] {counts}"


def category(n: dict) -> str:
    """분야(기업마당 대분류). 없으면 빈 글자."""
    return (n.get("category_major") or "").strip()


def agency(n: dict) -> str:
    """소관 기관(정리층 org_raw), 없으면 수행 기관. 둘 다 없으면 빈 글자."""
    return (n.get("org_raw") or n.get("executor_org_name") or "").strip()


# ---------- 글자 본문 ----------
def _text_line(n: dict, today: date, site: str | None) -> str:
    dd = _dday(n, today)
    head = f"- {n.get('title') or n['notice_id']}" + (f" ({dd}, 마감 {n['application_end'][:10]})" if dd else "")
    meta = " · ".join(x for x in (f"[{category(n)}]" if category(n) else "", agency(n)) if x)
    rows = ([meta] if meta else []) + ([f"※ {maybe_note(n)}"] if maybe_note(n) else []) + summary_lines(n)
    return head + "".join(f"\n  {x}" for x in rows) + (f"\n  {site}/notices/{n['notice_id']}" if site else "")


def text_body(item: dict, today: date, site: str | None, unsub: str | None = None) -> str:
    parts = [f"[{title}]\n" + "\n".join(_text_line(n, today, site) for n in item[k]) for k, title, _ in SECTIONS if item.get(k)]
    total = sum(len(item.get(k) or []) for k, _, _ in SECTIONS)
    return (f"{who(item)}님, 오늘 확인할 공고 {total}건입니다.\n\n" + "\n\n".join(parts)
            + (f"\n\n전체 공고 보기: {site}/notices" if site else "") + "\n\n" + FOOT + (f"\n알림 설정: {site}/my/alerts" if site else "")
            + (f"\n메일 알림 끄기: {unsub}" if unsub else ""))


# ---------- HTML 본문 ----------
def _badge(label: str, fg: str, bg: str) -> str:
    return (f'<span style="display:inline-block;padding:2px 8px;margin:0 6px 4px 0;border-radius:999px;font-size:12px;'
            f'font-weight:600;color:{fg};background:{bg};">{escape(label)}</span>')


def _card(n: dict, today: date, site: str | None) -> str:
    d = days_left(n, today)
    badges = ""
    if d is not None:
        hot = d <= 3
        badges += _badge(_dday(n, today), C["bad"] if hot else C["accent"], C["bad_bg"] if hot else "#eaf0ff")
        badges += f'<span style="font-size:12px;color:{C["muted"]};margin-right:8px;">마감 {escape(n["application_end"][:10])}</span>'
    if category(n):
        badges += _badge(category(n), C["muted"], C["chip"])
    if maybe_note(n):
        badges += "<br>" + _badge("⚠ " + maybe_note(n), C["warn"], C["warn_bg"])
    org = (f'<div style="margin:0 0 8px 0;font-size:13px;color:{C["muted"]};">{escape(agency(n))}</div>' if agency(n) else "")
    title = escape(n.get("title") or n["notice_id"])
    url = f"{site}/notices/{n['notice_id']}" if site else None
    title_html = (f'<a href="{escape(url, quote=True)}" style="color:{C["text"]};text-decoration:none;">{title}</a>' if url else title)
    rows = ""
    for line in summary_lines(n):
        k, _, v = line.partition(": ")
        rows += (f'<tr><td style="padding:3px 10px 3px 0;vertical-align:top;white-space:nowrap;font-size:13px;color:{C["muted"]};">'
                 f'{escape(k)}</td><td style="padding:3px 0;font-size:13px;color:{C["text"]};line-height:1.5;word-break:break-all;">'
                 f'{escape(v)}</td></tr>')
    button = (f'<a href="{escape(url, quote=True)}" style="display:inline-block;margin-top:10px;padding:8px 14px;border-radius:8px;'
              f'background:{C["accent"]};color:#ffffff;font-size:13px;font-weight:600;text-decoration:none;">공고 자세히 보기 →</a>'
              if url else "")
    return (f'<tr><td style="padding:0 0 12px 0;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="background:{C["panel"]};border:1px solid {C["line"]};border-radius:12px;"><tr><td style="padding:16px 18px;">'
            f'<div>{badges}</div><div style="margin:6px 0 8px 0;font-size:16px;font-weight:700;line-height:1.45;color:{C["text"]};">'
            f'{title_html}</div>' + org + (f'<table role="presentation" cellpadding="0" cellspacing="0">{rows}</table>' if rows else "")
            + button + "</td></tr></table></td></tr>")


def html_body(item: dict, today: date, site: str | None, unsub: str | None = None) -> str:
    total = sum(len(item.get(k) or []) for k, _, _ in SECTIONS)
    summary = " · ".join(f"{short} {len(item[k])}건" for k, _, short in SECTIONS if item.get(k))
    body = ""
    for k, title, _ in SECTIONS:
        if not item.get(k):
            continue
        body += (f'<tr><td style="padding:18px 0 10px 0;font-size:14px;font-weight:700;color:{C["muted"]};">'
                 f'{escape(title)} <span style="color:{C["accent"]};">{len(item[k])}</span></td></tr>')
        body += "".join(_card(n, today, site) for n in item[k])
    all_btn = (f'<tr><td align="center" style="padding:8px 0 20px 0;"><a href="{escape(site, quote=True)}/notices" '
               f'style="display:inline-block;padding:10px 20px;border-radius:8px;border:1px solid {C["accent"]};'
               f'color:{C["accent"]};font-size:14px;font-weight:700;text-decoration:none;">전체 공고 보기 →</a></td></tr>'
               if site else "")
    settings = (f'<a href="{escape(site, quote=True)}/my/alerts" style="color:{C["accent"]};">마이페이지에서 알림 설정 바꾸기</a>'
                if site else "")
    if unsub:
        settings += (" · " if settings else "") + (f'<a href="{escape(unsub, quote=True)}" style="color:{C["muted"]};">'
                                                   '메일 알림 끄기</a>')
    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(subject(item))}</title></head>'
            f'<body style="margin:0;padding:0;background:{C["bg"]};">'
            f'<div style="display:none;max-height:0;overflow:hidden;">{escape(summary)} — 마감과 자격은 공고 원문으로 확인하세요.</div>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{C["bg"]};font-family:{FONT};">'
            f'<tr><td align="center" style="padding:24px 12px;">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;">'
            f'<tr><td style="padding:0 0 4px 0;font-size:20px;font-weight:800;color:{C["text"]};">지원각'
            f'<span style="font-size:13px;font-weight:600;color:{C["muted"]};"> · 지원사업 알림</span></td></tr>'
            f'<tr><td style="padding:0 0 4px 0;font-size:24px;font-weight:800;color:{C["text"]};line-height:1.35;">'
            f'{escape(who(item))}님, 오늘 확인할 공고 {total}건</td></tr>'
            f'<tr><td style="font-size:14px;color:{C["muted"]};">{escape(summary)}</td></tr>'
            f'{body}{all_btn}'
            f'<tr><td style="padding:16px 4px 0 4px;border-top:1px solid {C["line"]};font-size:12px;line-height:1.6;color:{C["muted"]};">'
            f'{escape(FOOT)}<br>{settings}</td></tr>'
            f'</table></td></tr></table></body></html>')


def compose(item: dict, today: date, site: str | None, unsub: str | None = None) -> tuple[str, str, str]:
    """(제목, 글자 본문, HTML 본문). unsub: 수신 거부 화면 주소(없으면 링크를 넣지 않는다)."""
    return subject(item), text_body(item, today, site, unsub), html_body(item, today, site, unsub)
