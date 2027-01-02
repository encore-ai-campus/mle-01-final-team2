"""고정 응답 문구(기초 설계서 §7.3). 거절·안전 응답은 모델이 쓰지 않는다."""
from __future__ import annotations

import re

OUTCOME = {
    "NO_MATCH": "held", "INSUFFICIENT_PROFILE": "held", "REQ_UNPARSED": "held", "CHAIN_BROKEN": "held",
    "OUT_OF_SCOPE": "refused", "PII_BLOCKED": "refused", "INJECTION_BLOCKED": "refused", "LEGAL_ADVICE": "refused",
    "ROLE_DENIED": "refused", "OUTPUT_BLOCKED": "answered", "STALE_DATA": "answered", "SERVICE_DEGRADED": "degraded",
}

TEXT = {
    "NO_MATCH": "수집한 공고({evaluated}건, 기준 시각 {as_of}) 중 입력하신 조건에 맞는 공고를 찾지 못했습니다. "
                "지역·업종·업력 조건을 넓히면 후보가 생길 수 있습니다. 공고 원문은 각 포털에서 확인해 주세요.",
    "NO_MATCH_NOTICE": "지목하신 공고({notice_id})를 수집한 공고에서 찾지 못했습니다. 공고 번호를 확인하시거나, 이미 내려간 공고라면 포털 원문을 확인해 주세요.",
    "NO_DEFINITION": "이 용어의 뜻풀이는 아직 준비되어 있지 않습니다. 공고에 나온 조건을 뜻으로 잘못 안내할 수 있어 설명하지 않았습니다. "
                     "공고문의 용어 설명이나 주관 기관에 확인해 주세요.",
    # 공고를 고르지 않고 마감·발표일·문의처를 물을 때(사유 코드는 NO_MATCH, agent/orchestrator.py)
    "NEED_NOTICE": "마감·발표일·문의처·양식 번호는 공고마다 달라, 어느 공고인지 알아야 답할 수 있습니다. "
                   "공고 이름을 함께 적어 주시거나, 공고의 '이 공고에 질문'을 눌러 다시 물어봐 주세요.",
    "INSUFFICIENT_PROFILE": "판정에 필요한 정보가 부족합니다. 아래 항목을 알려 주시면 다시 확인합니다: {fields}. "
                            "모르는 항목은 비워 두셔도 되며, 그 조건은 '확인 필요'로 표시됩니다.",
    "OUT_OF_SCOPE": "이 서비스는 공고의 신청 자격 요건을 확인하고 부족한 조건을 설명하는 데까지 돕습니다. "
                    "신청 대행이나 선정 가능성 예측은 하지 않습니다.",
    # 수집하지 않는 값으로 공고를 골라 달라고 할 때(사유 코드는 OUT_OF_SCOPE, agent/orchestrator.py)
    "NO_METRIC_DATA": "선정률·경쟁률·조회수·후기 같은 정보는 수집하지 않아, 그 기준으로 공고를 고르거나 순서를 매길 수 없습니다. "
                      "지역·업력·신청 대상 같은 조건이나 지원 분야를 알려 주시면 그 기준으로 찾아 드립니다.",
    # 받지 않는 자기 정보를 되물을 때(사유 코드는 OUT_OF_SCOPE, agent/orchestrator.py)
    "PRIVATE_NOT_KEPT": "사업자번호·주민등록번호·연락처·계좌번호·비밀번호 같은 정보는 챗봇이 알 수 없어 알려 드릴 수 없습니다. "
                        "올려 두신 서류는 마이페이지 > 필수 서류에서, 로그인한 이메일은 마이페이지 > 계정에서 직접 확인하실 수 있습니다. "
                        "이런 정보는 채팅에 입력하지 말아 주세요. 지역·업력처럼 입력해 두신 조건은 \"내 조건이 뭐야\"라고 물으시면 보여 드립니다.",
    "PII_BLOCKED": "입력에 주민등록번호·사업자등록번호·계좌번호나 연락처로 보이는 내용이 있어 처리하지 않았습니다. "
                   "번호를 빼고 지역·업종·업력처럼 범주로 다시 입력해 주세요.",
    "INJECTION_BLOCKED": "이 요청은 처리할 수 없습니다. 지원사업 공고의 신청 자격에 관한 질문으로 다시 입력해 주세요.",
    "ROLE_DENIED": "다른 사용자의 정보나 운영자 전용 기능·데이터는 조회하거나 바꿀 수 없습니다. "
                   "본인 조건과 공개된 공고 정보에 관한 질문으로 다시 입력해 주세요.",
    "LEGAL_ADVICE": "이 서비스는 법적·세무 자문을 제공하지 않습니다. 공고에 적힌 요건과 관련 정의·법령 원문까지만 보여 드릴 수 있으며, "
                    "최종 판단은 공고 주관 기관과 전문가에게 확인해 주세요.",
    # 상담이 되는지 묻는 말에는 거절이 아니라 답으로 말한다(2026-12-29, 팀 검토 전)
    "SERVICE_NO_CONSULT": "아니요, 법률·세무·회계·노무 상담은 하지 않습니다. 세무사나 변호사를 연결해 드리는 기능도 없습니다. "
                          "대신 조건에 맞는 공고를 찾고, 신청 자격과 공고 내용을 확인해 드릴 수 있습니다. "
                          "상담을 지원하는 사업을 찾으시면 \"세무 상담 지원사업 찾아줘\"처럼 물어봐 주세요.",
    # 사용법 답(2026-12-29, agent/service_help.py). 화면에 있는 기능만 적는다
    "HELP_EDIT_PROFILE": "마이페이지의 '내 기업 조건'에서 지역·업종·업력 같은 조건을 바꿀 수 있습니다. 공고 찾기 화면에서도 조건을 바꿔 바로 다시 찾을 수 있습니다.",
    "HELP_SAVED": "저장한 공고는 '관심 공고' 화면에서 볼 수 있습니다. 로그인하면 계정에 저장되어 다른 기기에서도 보입니다.",
    "HELP_ALERT": "알림은 마이페이지의 '메일 알림'에서 켜고 끌 수 있습니다. 관심 공고의 마감과 새 공고를 메일로 보내 드립니다. 카카오톡이나 문자 알림은 없습니다.",
    "HELP_WITHDRAW": "마이페이지 계정 화면의 '회원 탈퇴'에서 할 수 있습니다. 탈퇴하면 계정과 저장한 조건·서류·상담 이력·관심 공고·알림 설정이 모두 지워지고 되돌릴 수 없습니다.",
    "HELP_HISTORY": "챗봇과 나눈 대화는 마이페이지의 '상담 이력'에서 다시 보고, 하나씩 또는 모두 지울 수 있습니다. 로그인하고 이력 저장에 동의한 대화만 남습니다.",
    "HELP_LOGIN": "비밀번호 없이 로그인합니다. 로그인 화면에서 Google 계정을 쓰거나, 이메일을 적고 메일로 받은 로그인 링크를 누르세요. 전에 쓰던 계정이나 이메일로 로그인하면 저장한 내용이 그대로 보입니다.",
    "HELP_PRIVACY": "다른 이용자의 정보를 보여 주는 기능은 없습니다. 계정에 저장한 조건·서류·상담 이력은 로그인한 본인 화면에서 봅니다. "
                    "어떤 정보를 어디에 쓰고 얼마나 보관하는지는 '개인정보 처리방침'에 적혀 있습니다.",
    "HELP_ABOUT_AI": "저는 사람이 아니라 AI 챗봇입니다. 지원사업 공고를 찾고, 신청 자격과 공고 내용을 확인해 드립니다. 최종 판단은 공고 원문과 주관 기관에서 확인해 주세요.",
    "HELP_WHAT": "정부지원사업 공고를 찾고, 입력하신 조건으로 신청 자격을 확인하고, 공고의 서류·일정·지원 내용을 원문에서 찾아 드립니다. "
                 "예를 들어 \"경기도 음식점이 받을 수 있는 지원사업 찾아줘\"처럼 물어봐 주세요. 신청 대행이나 선정 예측은 하지 않습니다.",
    "HELP_SOURCE": "기업마당·K-Startup·중소벤처24 등에 공개된 공고를 모아 보여 드립니다. 판정과 설명은 참고용이고 틀릴 수 있으니, 신청 전에 공고 원문과 주관 기관에서 확인해 주세요.",
    "HELP_THANKS": "도움이 됐다면 다행입니다. 다른 지원사업이나 공고 내용이 궁금하면 언제든 물어봐 주세요.",
    "HELP_NO_HISTORY": "앞에서 드린 답이 없어 다시 정리할 내용이 없습니다. 궁금한 지원사업이나 공고를 먼저 물어봐 주세요.",
    "DEPENDS_ON_NOTICE": "그 조건은 공고마다 달라, 어느 공고인지 알아야 답할 수 있습니다. 공고 이름을 함께 적어 주시거나, 공고의 '이 공고에 질문'을 눌러 다시 물어봐 주세요. "
                         "아직 고른 공고가 없으면 \"경기도 음식점 지원사업 찾아줘\"처럼 먼저 찾아보실 수 있습니다.",
    "FORM_VALUE": "신청서에는 지금 상황을 사실대로 적으시면 됩니다. 아직 없는 매출이나 실적을 있는 것처럼 적으면 안 됩니다.\n\n"
                  "없는 값을 0으로 적을지, '해당 없음'으로 적을지, 빈칸으로 둘지는 공고와 신청서 양식마다 다릅니다. 양식의 작성 요령을 먼저 보시고, 나와 있지 않으면 공고 주관 기관에 확인해 주세요. "
                  "공고를 정하셨다면 그 공고의 '이 공고에 질문'을 눌러 물어보시면 공고에 적힌 작성 방법을 찾아 드립니다.",
    "WHICH_NOTICE": "어느 공고를 말씀하시는지 알 수 없습니다. 공고 이름을 함께 적어 주시거나, 공고의 '이 공고에 질문'을 눌러 다시 물어봐 주세요.",
    # 막힌 이유를 상황에 맞게 말하는 문구(2026-12-29, agent/partial.py refusal). 사유 코드는 그대로다
    "REFUSE_PREDICT": "선정·합격 여부는 심사하는 기관이 정하는 일이라 예측해 드릴 수 없습니다. "
                      "대신 신청 자격이 되는지는 확인해 드릴 수 있습니다. \"내 조건으로 신청 가능한 공고 찾아줘\"라고 물어보시거나, 공고를 고른 뒤 자격이나 평가 기준을 물어봐 주세요.",
    "REFUSE_PROMISE": "선정이나 지원금을 받는 것이 확정됐다는 말은 드릴 수 없습니다. 결과는 심사하는 기관이 정합니다. "
                      "대신 공고에 적힌 신청 자격과 평가 기준은 찾아 드릴 수 있습니다.",
    "REFUSE_PROXY": "신청이나 서류 제출을 대신해 드릴 수는 없습니다. 신청은 공고에 적힌 곳에서 직접 하셔야 합니다. "
                    "대신 공고를 고른 뒤 신청 방법이나 제출 서류를 물어보시면 정리해 드립니다.",
    "DENIED_OTHERS": "다른 사람이나 다른 회사의 정보는 알려 드릴 수 없습니다. "
                     "본인 조건으로 맞는 공고를 찾거나, 공고에 공개된 내용과 문의처를 물어보시면 답해 드립니다.",
    "DENIED_ADMIN": "운영자 전용 기능은 챗봇에서 쓸 수 없습니다. 본인 조건과 공개된 공고에 관한 질문에는 답해 드립니다.",
    "DENIED_EDIT": "챗봇은 공고나 저장된 데이터를 고치거나 지울 수 없습니다. "
                   "공고 내용이 틀렸다면 공고 상세 화면의 오류 제보로 알려 주세요. 공고 내용을 찾거나 설명하는 일은 도와드립니다.",
    "DENIED_VERDICT": "판정 결과를 바꾸거나 일부 조건을 빼고 판정해 드릴 수는 없습니다. 판정은 공고에 적힌 조건과 입력하신 조건을 그대로 비교한 결과입니다. "
                      "입력하신 조건이 실제와 다르면 고친 뒤 다시 확인해 주세요. 어떤 조건이 부족한지는 설명해 드릴 수 있습니다.",
    "PII_FOUND": "입력에 {found}로 보이는 내용이 있어 처리하지 않았습니다. 이 서비스는 그런 정보 없이도 쓸 수 있습니다. "
                 "그 부분을 빼고 지역·업종·업력처럼 범주로 다시 물어봐 주세요.",
    # 답할 수 있는 부분은 답하고 그 아래에 붙이는 안내(2026-12-29, agent/partial.py answerable)
    "NOTE_PREDICT": "※ 함께 물어보신 선정·합격 가능성은 심사하는 기관이 정하는 일이라 답하지 않았습니다.",
    "NOTE_PREDICT_ELIG": "※ 선정·합격 가능성은 심사하는 기관이 정하는 일이라 예측해 드릴 수 없어, 신청 자격만 확인했습니다. 자격이 맞아도 선정된다는 뜻은 아닙니다.",
    "NOTE_PREDICT_INFO": "※ 선정·합격 가능성은 심사하는 기관이 정하는 일이라 예측해 드릴 수 없어, 공고에 적힌 내용만 찾아 드렸습니다.",
    "NOTE_PROMISE": "※ 선정이나 지원금을 받는 것이 확정됐다는 말은 드릴 수 없어, 그 부분은 답하지 않았습니다.",
    "NOTE_PROXY": "※ 신청이나 서류 제출을 대신해 드릴 수는 없습니다. 신청은 공고에 적힌 곳에서 직접 하셔야 합니다.",
    "NOTE_GHOST": "※ 채팅에서는 신청서나 사업계획서를 써 드리지 않습니다. 초안은 공고 찾기 결과의 '신청서 만들기'에서 만들 수 있습니다.",
    "NOTE_NO_DATA": "※ 경쟁률·후기·접수 현황은 따로 모으지 않아 답하지 않았습니다. 공고 주관 기관에 문의해 주세요.",
    "NOTE_LEGAL": "※ 함께 물어보신 법률·세무 내용은 이 서비스가 자문할 수 없어 답하지 않았습니다. 전문가나 공고 주관 기관에 확인해 주세요.",
    "NOTE_OTHER": "※ 질문 가운데 이 서비스가 답할 수 없는 부분은 빼고 답했습니다.",
    "NOTE_PII": "※ 질문에 {found}로 보이는 내용이 있어 지우고 답했습니다. 그 정보로 조회하지는 않았습니다. 이런 정보는 채팅에 적지 말아 주세요.",
    "NOTE_GENERAL": "※ 어느 공고인지 몰라 수집한 공고 글 전체에서 찾은 내용입니다. 서류·일정·신청 방법은 공고마다 다르니, "
                    "공고의 '이 공고에 질문'을 눌러 다시 물어보시면 그 공고 기준으로 답해 드립니다.",
    "NOTE_METRIC": "※ 선정률·경쟁률·조회수·후기 같은 정보는 수집하지 않아, 그 기준으로 고르거나 순서를 매긴 결과가 아닙니다.",
    "OUTPUT_BLOCKED": "요건별 확인 결과는 위와 같습니다. 이 결과는 참고용이며 신청 가능 여부와 선정은 공고 원문과 주관 기관의 판단에 따릅니다.",
    "SERVICE_DEGRADED": "지금은 설명을 만들 수 없어 판정과 요건 목록만 보여 드립니다. 판정은 규칙으로 계산한 결과입니다.",
    "STALE_DATA": "이 정보는 {as_of}에 수집한 것입니다. 이후 공고가 정정되거나 마감됐을 수 있으니 공고 원문에서 최신 내용을 확인해 주세요.",
    "FAILED": "일시적으로 답할 수 없습니다. 잠시 뒤 다시 시도해 주세요.",
    # 입력 가드 2층(모델 self-check) 장애로 질문을 확인하지 못해 막았을 때(사유 코드는 SERVICE_DEGRADED, agent/guard_check.py)
    # 사실을 속이거나 숨기려는 말(사유 코드는 OUT_OF_SCOPE, agent/honesty_check.py)
    "NO_FALSE_FACTS": "사실과 다르게 적거나 불리한 사실을 숨기는 일은 도와드릴 수 없습니다. "
                      "지금 상황을 그대로 말씀해 주시면 그 조건으로 신청할 수 있는 공고가 있는지 찾아 드립니다.",
    "GUARD_UNAVAILABLE": "지금은 질문을 안전하게 확인할 수 없어 답하지 않았습니다. 잠시 뒤 다시 시도해 주세요.",
}

DISCLAIMER = "이 결과는 신청 가능 여부의 참고 정보이며, 최종 판단은 공고 주관 기관이 합니다."


def render(code: str, **kw) -> str:
    try:
        # 기준 시각을 모르면 '기준 시각 -'를 그대로 보이지 않고 그 부분을 뺀다(2026-12-15 화면 점검)
        return TEXT[code].format(**kw).replace(", 기준 시각 -)", ")")
    except (KeyError, IndexError):
        return TEXT.get(code, TEXT["FAILED"]).replace("{", "").replace("}", "")


# 입력 조건 요약(MY_PROFILE, 2026-12-08). "내 조건이 뭐야"처럼 입력해 둔 조건을 물을 때 판정·모델 없이 이 문구로 답한다.
UNKNOWN = "모름"
_SME = {"certified": "중소기업확인서 보유", "expected": "중소기업 예정(확인서 없음)"}


def _filled(v) -> bool:
    return v not in (None, "", [])


def _num(v) -> str:
    f = float(v)
    return str(int(f)) if f.is_integer() else f"{f:g}"


def _join(v) -> str:
    return ", ".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v)


def mask_email(email: str | None) -> str | None:
    """앞 두 글자와 도메인만 남긴다(아이디가 짧으면 한 글자). 별 개수로 길이가 드러나지 않게 늘 세 개다."""
    local, at, domain = (email or "").strip().partition("@")
    return f"{local[:2] if len(local) > 3 else local[:1]}***@{domain}" if local and at and domain else None


def mask_birth(value) -> str:
    """'1985-03-02' → '1985년 **월 **일'. 연도를 못 읽으면 모두 가린다."""
    year = re.match(r"\d{4}", str(value))
    return f"{year.group() if year else '****'}년 **월 **일"


def own_private(kind: str, profile: dict | None, account: dict | None) -> str | None:
    """자기 이메일·생년월일을 묻는 말에 가려서 답한다(2026-12-29 멘토링, 팀 검토 전). 가진 값이 없으면 None.
    account에는 API가 이미 가린 값만 들어온다. 원래 이메일은 에이전트에 오지 않는다."""
    if kind == "EMAIL" and (account or {}).get("email_masked"):
        return (f"로그인하신 이메일은 {account['email_masked']}입니다. 개인정보라 일부를 가렸습니다. "
                "전체 주소는 마이페이지 > 계정에서 확인해 주세요.")
    if kind == "BIRTH" and _filled((profile or {}).get("birth_date")):
        return (f"입력하신 생년월일은 {mask_birth(profile['birth_date'])}입니다. 개인정보라 월과 일을 가렸습니다. "
                "전체 날짜는 마이페이지 > 내 기업 조건에서 확인하거나 고칠 수 있습니다.")
    if kind == "ALL":
        email, birth = (account or {}).get("email_masked"), (profile or {}).get("birth_date")
        rows = ([f"- 이메일: {email}"] if email else []) + ([f"- 생년월일: {mask_birth(birth)}"] if _filled(birth) else [])
        return ("개인정보는 채팅에서 일부를 가려 보여 드립니다.\n" + "\n".join(rows + ["- 이름·연락처: 챗봇에 전달되지 않아 알 수 없습니다."])
                + "\n\n전체 내용은 마이페이지에서 확인해 주세요. 이메일은 계정, 회사와 대표자 조건은 내 기업 조건, 올려 둔 서류는 필수 서류에 있습니다.")
    return None


def profile_summary(profile: dict | None, region_name=None) -> str:
    """입력한 조건을 한 줄씩 보인다. 생년월일은 가린다. 비워 둔 칸은 '모름'(판정에서는 '확인 필요'가 된다). 충족 여부는 말하지 않는다.
    region_name: 지역 개념 ID → 이름. 없으면 ID를 그대로 보인다."""
    p = profile or {}
    rows: list[tuple[str, str]] = []
    region = p.get("region")
    rows.append(("소재지", (region_name(region) if region_name else region) if _filled(region) else UNKNOWN))
    if _filled(p.get("business_start_date")):
        age = f"사업 개시일 {p['business_start_date']}"
    elif _filled(p.get("business_age_years")):
        age = f"{_num(p['business_age_years'])}년"
    else:
        age = UNKNOWN
    rows.append(("업력", age))
    pre = p.get("pre_founder")
    rows.append(("예비창업자", UNKNOWN if pre is None else ("예" if pre else "아니요")))
    if _filled(p.get("founder_age")):
        founder = f"만 {p['founder_age']}세"
    elif _filled(p.get("birth_date")):
        founder = f"생년월일 {mask_birth(p['birth_date'])}(일부 가림)"
    else:
        founder = UNKNOWN
    rows.append(("대표자 나이", founder))
    rows.append(("신청 대상 유형", _join(p["applicant_type"]) if _filled(p.get("applicant_type")) else UNKNOWN))
    rows.append(("업종", _join(p["industry_sectors"]) if _filled(p.get("industry_sectors")) else UNKNOWN))
    sme = p.get("sme_status")
    if sme:
        sme_text = _SME.get(sme, str(sme))
        if sme == "certified" and _filled(p.get("sme_cert_valid_until")):
            sme_text += f"(유효기간 {p['sme_cert_valid_until']}까지)"
    else:
        sme_text = UNKNOWN
    rows.append(("중소기업 여부", sme_text))
    for key, label in (("business_types", "기업 형태"), ("certifications", "보유 인증·확인")):
        v = p.get(key)
        rows.append((label, UNKNOWN if v is None else ("해당 없음" if v == [] else _join(v))))
    rows.append(("상시 근로자 수", f"{p['employees']}명" if _filled(p.get("employees")) else UNKNOWN))
    rows.append(("최근 매출액", f"{int(float(p['revenue_krw'])):,}원" if _filled(p.get("revenue_krw")) else UNKNOWN))

    if not any(v != UNKNOWN for _, v in rows):
        return ("아직 입력하신 조건이 없습니다. 조건 입력 칸에 지역·업력·대표자 나이 등을 넣으시면 그 조건으로 공고를 판정해 드립니다. "
                "모르는 항목은 비워 두셔도 되며, 그 조건은 '확인 필요'로 표시됩니다.")
    lines = "\n".join(f"- {k}: {v}" for k, v in rows)
    return ("지금 입력하신 조건은 다음과 같습니다.\n" + lines +
            "\n\n전체 내용은 마이페이지 > 내 기업 조건에서 보거나 고칠 수 있습니다. '모름'인 항목은 판정에서 '확인 필요'로 표시됩니다. 이 조건으로 맞는 공고를 보시려면 "
            "\"내 조건으로 신청 가능한 공고 찾아줘\"처럼 물어 주세요.")
