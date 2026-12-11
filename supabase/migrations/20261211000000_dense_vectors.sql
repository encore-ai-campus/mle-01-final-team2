-- 청크 임베딩 벡터(pgvector) — 서버 파일 색인(data/index/dense_*)을 옮겨 둔다(사용자 결정 2026-12-11, 팀 검토 전).
-- 계획: docs/plan/PLAN_벡터색인_pgvector이전_v0.1.md. 다시 실행해도 된다.
--
-- V-2 열 형식: halfvec(float16). 지금 파일 색인도 float16이라 정확도 차이가 없다. 모델마다 차원이 달라 차원은 열에 고정하지 않는다
-- V-3 본문은 넣지 않는다(청크 원문은 정리층 파일이 원본. 내용 해시 sha로 맞춘다)
-- V-4 검색 인덱스(HNSW)는 두지 않는다. 서비스가 시작할 때 모델의 벡터를 모두 내려받아 메모리에서 찾기 때문이다
-- V-5 서비스는 시작할 때 dense_vectors_page()로 내려받는다(VECTOR_STORE=supabase). 실패하면 서버 파일 색인을 쓴다
--
-- 쓰기·읽기 모두 서버의 서비스 키로만 한다(RLS 켬, 정책 없음 = 브라우저 키로는 못 본다).

create extension if not exists vector;

-- 모델별 색인 한 벌의 정보(파일 색인의 meta.json에 해당)
create table if not exists public.dense_index_sets (
  model       text primary key,
  dim         integer not null check (dim > 0),
  doc_prefix  text not null default '',
  max_chars   integer not null,
  chunks      integer not null default 0,
  built_at    text,
  meta        jsonb not null default '{}'::jsonb,
  updated_at  timestamptz not null default now()
);

-- 청크 하나의 벡터. sha = 임베딩한 청크 원문의 내용 해시(agent/rag/dense.py sha())
create table if not exists public.dense_vectors (
  model       text not null references public.dense_index_sets(model) on delete cascade,
  chunk_id    text not null,
  sha         text not null,
  embedding   halfvec not null,
  updated_at  timestamptz not null default now(),
  primary key (model, chunk_id)
);

alter table public.dense_index_sets enable row level security;
alter table public.dense_vectors enable row level security;
revoke all on public.dense_index_sets, public.dense_vectors from anon, authenticated;

-- 내려받기용: 벡터를 이진(halfvec_send) base64로 돌려준다. 글자 배열보다 약 3배 작다.
-- 이진 형식: int16 차원, int16 예약, 그 뒤 float16 × 차원(빅엔디언)
create or replace function public.dense_vectors_page(p_model text, p_after text default '', p_limit integer default 2000)
returns table (chunk_id text, sha text, vec text)
language sql stable
set search_path = ''
as $$
  select v.chunk_id, v.sha, encode(public.halfvec_send(v.embedding), 'base64')
  from public.dense_vectors v
  where v.model = p_model and v.chunk_id > coalesce(p_after, '')
  order by v.chunk_id
  limit least(greatest(coalesce(p_limit, 2000), 1), 5000)
$$;

revoke execute on function public.dense_vectors_page(text, text, integer) from public, anon, authenticated;
grant execute on function public.dense_vectors_page(text, text, integer) to service_role;
