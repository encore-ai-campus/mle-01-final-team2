"""서비스의 현재 날짜와 재현 평가 기준일을 구분한다. 공고 ID·운영 데이터에 의존하지 않는다."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.graphrag import clock
from tools.graphrag.engine import Engine, TODAY
from api.services.notices import NoticeService


def notice(deadline, *, open_=True):
    return {"notice_id": "SYNTHETIC:DATE", "source": "KSTARTUP", "title": "날짜 경계 시험",
            "deadline": deadline, "is_open": open_, "apply_status_kind": "DATE_RANGE",
            "detail_url": "https://example.invalid/date", "fetched_at": "2000-01-01"}


def engine(*, live=False, as_of=None, notices=()):
    data = {"rg": None, "notices": list(notices), "chunks": [], "skipped": []}
    with patch("tools.graphrag.engine.cleaned.load_cleaned", return_value=data), \
            patch("tools.graphrag.engine.gold_bridge.load_all", return_value={}):
        return Engine(use_cleaned=True, live=live, as_of=as_of)


class DateModeTests(unittest.TestCase):
    def test_default_snapshot_and_explicit_date_are_reproducible(self):
        fixed = engine(as_of=date(2032, 2, 29))
        snapshot = engine()
        with patch("tools.graphrag.engine.today_kst", return_value=date(2040, 1, 1)):
            self.assertEqual(fixed.reference_date, date(2032, 2, 29))
            self.assertEqual(snapshot.reference_date.isoformat(), TODAY)

    def test_live_and_fixed_modes_cannot_be_mixed(self):
        with self.assertRaises(ValueError):
            engine(live=True, as_of=date(2032, 1, 1))

    def test_live_deadline_inclusive_today_closed_tomorrow_without_restart(self):
        e = engine(live=True)
        n = notice("2031-12-31")
        with patch("tools.graphrag.engine.today_kst", return_value=date(2031, 12, 31)):
            self.assertTrue(e.is_open(n))
        with patch("tools.graphrag.engine.today_kst", return_value=date(2032, 1, 1)):
            self.assertFalse(e.is_open(n))
            self.assertTrue(e.is_open(notice(None)))
            self.assertFalse(e.is_open(notice("2032-12-31", open_=False)))

    def test_notice_d_day_tracks_same_engine_day_after_midnight(self):
        e = engine(live=True)
        svc = NoticeService(e, raw={})
        with patch("tools.graphrag.engine.today_kst", return_value=date(2032, 2, 28)):
            self.assertEqual(svc._d_day("2032-02-29"), 1)
        with patch("tools.graphrag.engine.today_kst", return_value=date(2032, 3, 1)):
            self.assertEqual(svc._d_day("2032-02-29"), -1)
            self.assertFalse(e.is_open(notice("2032-02-29")))

    def test_explicit_notice_day_is_stable(self):
        svc = NoticeService(engine(live=True), raw={}, today="2032-02-29")
        with patch("tools.graphrag.engine.today_kst", return_value=date(2040, 1, 1)):
            self.assertEqual(svc._d_day("2032-03-01"), 1)

    def test_evaluate_all_uses_engine_reference_day(self):
        n = notice(None)
        e = engine(live=True, notices=[n])
        with patch("tools.graphrag.engine.today_kst", return_value=date(2032, 1, 1)), \
                patch("tools.graphrag.engine.evaluate_notice", return_value={}) as evaluate:
            e.evaluate_all(object())
        self.assertEqual(evaluate.call_args.kwargs["today"], date(2032, 1, 1))

    def test_api_service_constructs_live_engine(self):
        from api.services.eligibility import EngineEligibilityService

        with patch("tools.graphrag.engine.Engine") as ctor:
            EngineEligibilityService(use_cleaned=True)
        ctor.assert_called_once_with(use_cleaned=True, live=True)

    def test_fixed_api_evaluation_uses_offline_gold_without_loading_service_reviews(self):
        from api.services.eligibility import EngineEligibilityService

        data = {"rg": None, "notices": [], "chunks": [], "skipped": []}
        with tempfile.TemporaryDirectory(prefix="isolated-service-reviews-") as review_root, \
                patch("tools.graphrag.engine.cleaned.load_cleaned", return_value=data), \
                patch("tools.graphrag.engine.gold_bridge.load_all", side_effect=AssertionError("evaluation Gold loader used")), \
                patch("tools.graphrag.engine.gold_bridge.load_service", return_value={}) as load_service:
            service = EngineEligibilityService(
                use_cleaned=True, live=False, as_of=date(2026, 12, 4),
                include_development_gold=False, service_review_root=Path(review_root))

        load_service.assert_called_once_with(service_root=Path(review_root))
        self.assertFalse(service._engine._live)
        self.assertFalse(service._engine._include_development_gold)
        self.assertEqual(service._engine.reference_date, date(2026, 12, 4))

    def test_offline_engine_default_keeps_evaluation_gold_path(self):
        data = {"rg": None, "notices": [], "chunks": [], "skipped": []}
        with patch("tools.graphrag.engine.cleaned.load_cleaned", return_value=data), \
                patch("tools.graphrag.engine.gold_bridge.load_all", return_value={}) as load_gold:
            e = Engine(use_cleaned=True, live=False)

        load_gold.assert_called_once_with()
        self.assertTrue(e._include_development_gold)

    def test_korean_midnight_is_shared_by_graph_and_text2cypher(self):
        from api.repositories.graph import _today
        from agent.rag.text2cypher import today_kst

        instant = datetime(2031, 12, 31, 15, 0, tzinfo=timezone.utc)

        class FrozenDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

        with patch("tools.graphrag.clock.datetime", FrozenDatetime):
            self.assertEqual(clock.today_kst(), date(2032, 1, 1))
            self.assertEqual(_today(), "2032-01-01")
            self.assertEqual(today_kst(), "2032-01-01")
        self.assertEqual(clock.KST.utcoffset(None), timedelta(hours=9))


if __name__ == "__main__":
    unittest.main()
