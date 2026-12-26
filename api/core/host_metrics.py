"""서버(호스트) 자원과 예약 작업 상태 지표(2026-12-22 장애 복구 점검). 새 수집기를 띄우지 않고 API가 읽을 수 있는 것만 낸다.

- 디스크: `data/`는 호스트 폴더를 붙인 것이라 statvfs가 서버 디스크 값을 준다
- 메모리: 컨테이너의 /proc/meminfo는 호스트 전체 값이다(리눅스에서만)
- 예약 작업: deploy/aws/pipeline.sh·send_alerts.sh가 `data/pipeline/status/`에 남긴 기록
    <작업>.last = "<종료 코드> <끝난 시각 epoch>", <작업>.ok = "<마지막 성공 epoch>"
  스크립트가 메일을 못 보내는 상황(.env 없음, SES 장애)이나 크론이 아예 안 돈 경우도 "마지막 성공이 오래됨"으로 드러난다
- 적재 미완료: `data/pipeline/pending_load.json`(tools/pipeline/daily.py)에 남은 단계
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from prometheus_client.core import GaugeMetricFamily

DATA = Path(__file__).resolve().parents[2] / "data"
TASKS = ("daily", "collect_30min", "send_alerts")
# tools/pipeline/daily.py가 남기는 단계 이름. 파일 내용이 그대로 라벨이 되지 않게 아는 이름만 낸다
STEPS = ("graph_export", "aura_sync", "review_queue_build", "review_queue_supabase", "ingest_runs_supabase", "dense_index", "vector_push")


def memory_ratio(path: Path = Path("/proc/meminfo")) -> float | None:
    try:
        kv = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in path.read_text().splitlines() if ":" in line)}
        return kv["MemAvailable"] / kv["MemTotal"]
    except (OSError, KeyError, ValueError, IndexError, ZeroDivisionError):
        return None


def _numbers(path: Path, n: int) -> list[float] | None:
    try:
        parts = [float(x) for x in path.read_text(encoding="utf-8").split()]
    except (OSError, ValueError):
        return None
    return parts if len(parts) == n else None


class HostCollector:
    def __init__(self, data: Path = DATA, meminfo: Path = Path("/proc/meminfo")):
        self.data, self.meminfo = data, meminfo

    def collect(self):
        try:
            du = shutil.disk_usage(self.data)
            g = GaugeMetricFamily("jiwongak_host_disk_free_ratio", "서버 디스크 남은 비율(0~1)")
            g.add_metric([], du.free / du.total)
            yield g
        except (OSError, ZeroDivisionError):
            pass
        if (mem := memory_ratio(self.meminfo)) is not None:
            g = GaugeMetricFamily("jiwongak_host_memory_available_ratio", "서버 메모리 쓸 수 있는 비율(0~1)")
            g.add_metric([], mem)
            yield g
        # 라벨 이름을 job으로 하면 Prometheus 수집 라벨과 겹친다
        ok = GaugeMetricFamily("jiwongak_task_last_success_timestamp_seconds", "예약 작업이 마지막으로 성공한 시각", labels=["task"])
        rc = GaugeMetricFamily("jiwongak_task_last_exit_code", "예약 작업의 마지막 종료 코드", labels=["task"])
        fails = GaugeMetricFamily("jiwongak_task_consecutive_failures", "예약 작업이 연달아 실패한 횟수(성공하면 0)", labels=["task"])
        for t in TASKS:
            if v := _numbers(self.data / "pipeline" / "status" / f"{t}.fails", 1):
                fails.add_metric([t], v[0])
            if v := _numbers(self.data / "pipeline" / "status" / f"{t}.ok", 1):
                ok.add_metric([t], v[0])
            if v := _numbers(self.data / "pipeline" / "status" / f"{t}.last", 2):
                rc.add_metric([t], v[0])
        yield ok
        yield rc
        yield fails
        try:
            p = json.loads((self.data / "pipeline" / "pending_load.json").read_text(encoding="utf-8"))
            pending = {*(p.get("steps") or []), *(p.get("blocked") or [])}
        except (OSError, ValueError, AttributeError, TypeError):
            pending = set()
        g = GaugeMetricFamily("jiwongak_load_pending", "서비스 데이터는 바뀌었지만 적재하지 못한 단계(1=남음)", labels=["step"])
        for s in STEPS:
            g.add_metric([s], float(s in pending))
        yield g
