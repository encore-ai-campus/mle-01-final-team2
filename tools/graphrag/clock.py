"""서비스가 사용하는 한국 날짜. 재현 평가의 기준일은 호출자가 따로 고정한다."""
import re
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def today_kst() -> date:
    """프로세스를 다시 띄우지 않아도 한국 자정 이후 새 날짜를 반환한다."""
    return datetime.now(KST).date()


_INTEGRATED = re.compile(r"통합\s*공고")
_YEAR = re.compile(r"(?<!\d)20\d\d(?=\s*년)")


def past_year_plan(title: str | None, kind: str | None, deadline: str | None, today: date) -> bool:
    """해가 지난 통합 공고인가. 한 해 사업을 묶어 알리는 글이라 마감일이 없어, 해가 바뀌어도 모집 중으로 남았다
    (2027-01-02 사용자 결정, 팀 검토 전). 상시 접수·예산 소진처럼 접수 방식이 적힌 공고는 건드리지 않는다."""
    if kind != "VARIES_OR_TBD" or deadline or not _INTEGRATED.search(title or ""):
        return False
    years = [int(y) for y in _YEAR.findall(title or "")]
    return bool(years) and max(years) < today.year
