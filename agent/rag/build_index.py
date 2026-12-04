"""청크 임베딩 색인 만들기. 저장소 루트에서 실행한다.

  python -m agent.rag.build_index
  python -m agent.rag.build_index --open-only
  python -m agent.rag.build_index --batch 128

설정:
  EMBED_BASE_URL(없으면 VLLM_BASE_URL)
  EMBED_MODEL
  EMBED_DIM
  RAG_INDEX_DIR

실제 임베딩 재사용 및 색인 구축은 dense.build()가 담당한다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_BATCH = 256


def _positive_int(value: str) -> int:
    """양의 정수만 CLI 인자로 허용한다."""
    try:
        number = int(value)
    except ValueError as e:
        raise argparse.ArgumentTypeError(
            "배치 크기는 정수여야 합니다."
        ) from e

    if number <= 0:
        raise argparse.ArgumentTypeError(
            "배치 크기는 1 이상이어야 합니다."
        )

    return number


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    ap = argparse.ArgumentParser()

    ap.add_argument(
        "--open-only",
        action="store_true",
        help="모집 중 공고 청크만",
    )

    ap.add_argument(
        "--batch",
        type=_positive_int,
        default=DEFAULT_BATCH,
        help=f"임베딩 배치 크기(기본값: {DEFAULT_BATCH})",
    )

    a = ap.parse_args(argv)

    # 기존 저장소 실행 호환성을 유지하되 중복 등록은 방지한다.
    repo_path = str(REPO)

    if repo_path not in sys.path:
        sys.path.insert(0, repo_path)

    from tools.graphrag.engine import Engine

    from .dense import build
    from .embedder import (
        Embedder,
        EmbeddingError,
        config_from_env,
    )

    cfg = config_from_env()

    if cfg is None:
        print(
            "EMBED_MODEL과 EMBED_BASE_URL"
            "(또는 VLLM_BASE_URL)을 설정하세요.",
            file=sys.stderr,
        )
        return 2

    eng = Engine()
    chunks = eng.chunks

    if a.open_only:
        open_ids = {
            n["notice_id"]
            for n in eng.notices
            if eng.is_open(n)
        }

        chunks = [
            c for c in chunks
            if c["notice_id"] in open_ids
        ]

    # 빈 데이터로 인덱스 구축을 실행하지 않는다.
    if not chunks:
        print(
            "인덱스를 구축할 청크가 없습니다.",
            file=sys.stderr,
        )
        return 2

    try:
        meta = build(
            chunks,
            Embedder(cfg, timeout_s=120),
            cfg.index_path,
            batch=a.batch,
        )

    except EmbeddingError as e:
        print(
            f"임베딩 색인 구축 실패: {e}",
            file=sys.stderr,
        )
        return 1

    print(
        json.dumps(
            {
                **meta,
                "index": cfg.index_name,
                "input_layer": eng.input_layer,
            },
            ensure_ascii=False,
        )
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())