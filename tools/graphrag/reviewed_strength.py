"""Validate optional, human-reviewed strength without inferring it from wording."""


def strength_error(condition: dict) -> str | None:
    if 'strength' not in condition and 'strength_evidence' not in condition:
        return None  # Legacy records keep their attribute-based defaults.
    strength = condition.get('strength')
    if strength not in ('hard', 'soft'):
        return '강도는 hard(필수) 또는 soft(참고)여야 합니다'
    quote = condition.get('strength_evidence')
    raw = condition.get('raw_text')
    if not isinstance(quote, str) or not quote.strip() or not isinstance(raw, str) or quote not in raw:
        return '강도 근거가 조건 원문에 없거나 비어 있습니다'
    if strength == 'hard' and condition.get('condition_type') not in ('ELIGIBILITY', 'EXCLUSION'):
        return '우대·미분류 조건을 필수 자격으로 지정할 수 없습니다'
    return None
