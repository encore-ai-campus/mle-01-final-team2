"""서비스가 사용하는 한국 날짜. 재현 평가의 기준일은 호출자가 따로 고정한다."""
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def today_kst() -> date:
    """프로세스를 다시 띄우지 않아도 한국 자정 이후 새 날짜를 반환한다."""
    return datetime.now(KST).date()
