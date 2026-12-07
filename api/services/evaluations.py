"""판정 ID(`evaluation_id`, 명세 §5.0). 사용자 결정(2026-11-28, 팀 검토 전) X-5: 저장 없는 결정적 ID.

- ID = `ev_` + sha256(프로필(정렬 JSON) + 데이터 버전)의 앞 24자. 같은 조건·같은 데이터면 같은 ID다(재현성).
  공고 ID는 넣지 않는다: E-01 목록과 각 공고의 검증표(E-02)·추론 과정(E-03)·근거 위치(N-03)가 같은 ID를 쓴다.
- DB에 저장하지 않는다. 프로세스 메모리 캐시(TTL 30분)에만 프로필을 두고, 지나면 410 `EVALUATION_EXPIRED`.
  화면은 그때 `POST /api/eligibility/{notice_id}`(본문에 프로필)로 다시 판정한다(명세 E-02).
- 조건 값은 로그·트레이스에 남기지 않는다. 서버를 다시 켜면 캐시가 비고, 같은 조건으로 다시 판정하면 같은 ID가 나온다.
- 판정 기록은 만든 사용자(owner, 로그인 사용자 ID. 익명이면 None)에 묶는다. 캐시 키가 (owner, ID)라
  남의 evaluation_id를 알아도 내 캐시에는 없어 모르는 ID(410)와 같다. ID 자체는 결정적이라 사용자가 달라도 같을 수 있다.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field

TTL_SECONDS = 30 * 60
MAX_ENTRIES = 5000


def make_id(profile: dict, data_version: str) -> str:
    # Empty collections can mean explicit absence (e.g. no certificates); keep them distinct from unknown.
    body = json.dumps({"p": {k: v for k, v in profile.items() if v is not None and v != ""}, "v": data_version},
                      ensure_ascii=False, sort_keys=True, default=str)
    return "ev_" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:24]


@dataclass
class Evaluation:
    evaluation_id: str
    profile: dict
    parent_evaluation_id: str | None = None
    changed_fields: list[str] = field(default_factory=list)
    ask_count: int = 0
    created: float = 0.0
    owner: str | None = None  # 판정을 만든 사용자 ID(익명이면 None). 같은 owner만 다시 꺼낸다


class EvaluationCache:
    def __init__(self, ttl: float = TTL_SECONDS, now=time.monotonic):
        self.ttl, self.now = ttl, now
        self._items: dict[tuple[str | None, str], Evaluation] = {}  # (owner, evaluation_id) → 판정
        self._lock = threading.Lock()

    def put(self, profile: dict, data_version: str, *, owner: str | None, parent: Evaluation | None = None,
            changed_fields: list[str] | None = None) -> Evaluation:
        if parent is not None and parent.owner != owner:  # 남의 판정을 부모로 이어 쓰지 않는다
            raise ValueError("parent evaluation belongs to another owner")
        eid = make_id(profile, data_version)
        ev = Evaluation(eid, dict(profile), parent.evaluation_id if parent else None, changed_fields or [],
                        (parent.ask_count + 1) if parent else 0, self.now(), owner)
        key = (owner, eid)
        with self._lock:
            old = self._items.get(key)
            if old is not None and parent is None:  # 같은 조건으로 다시 판정: 되묻기 횟수·부모는 그대로, 시간만 늘린다
                old.created = ev.created
                return old
            self._items[key] = ev
            if len(self._items) > MAX_ENTRIES:
                for k in sorted(self._items, key=lambda k: self._items[k].created)[: len(self._items) - MAX_ENTRIES]:
                    del self._items[k]
        return ev

    def get(self, eid: str | None, *, owner: str | None) -> Evaluation | None:
        """owner가 만든 판정만 돌려준다. 남의 ID·만료·모르는 ID는 모두 None(라우터는 410)."""
        if not eid:
            return None
        key = (owner, eid)
        with self._lock:
            ev = self._items.get(key)
            if ev is None:
                return None
            if self.now() - ev.created > self.ttl:
                del self._items[key]
                return None
            return ev


_cache = EvaluationCache()


def get_cache() -> EvaluationCache:
    return _cache


def data_version(meta) -> str:
    """판정에 영향을 주는 버전 묶음(규칙·데이터·스키마). meta는 ResponseMeta. 모델 버전은 판정과 무관해 뺀다."""
    v = dict(getattr(meta, "versions", {}) or {})
    v.pop("model", None)
    return json.dumps(v, sort_keys=True, default=str)
