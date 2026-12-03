-- 지원각 챗봇 상담 이력(계정 저장). 다시 실행해도 된다.
-- 사용자 결정(2026-12-03, 팀 검토 전): PR #189의 브라우저(localStorage) 전용 상담 이력을 로그인 사용자 계정(서버)에도 둔다.
-- 앞 마이그레이션(20261129000000_system_tables.sql)의 auth.users·set_updated_at()을 쓴다.
-- 대화 한 묶음('새 대화'까지)을 한 행으로 둔다. turns는 웹이 그린 턴(질문·이벤트) 그대로(jsonb). 사용자당 최근 10개는 API가 지킨다.
-- 식별 정보 컬럼은 만들지 않는다. 탈퇴하면 함께 지워진다(on delete cascade). 사용자는 마이페이지에서 지울 수 있다.

create table if not exists public.chat_threads (
  user_id      uuid not null references auth.users(id) on delete cascade,
  id           text not null check (id ~ '^[A-Za-z0-9_:.\-]{1,100}$'),
  title        text not null default '' check (length(title) <= 200),
  notice_title text check (notice_title is null or length(notice_title) <= 300),
  turns        jsonb not null default '[]'::jsonb
               check (jsonb_typeof(turns) = 'array' and jsonb_array_length(turns) <= 8 and pg_column_size(turns) <= 1500000),
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  primary key (user_id, id));
create index if not exists idx_chat_threads_user_updated on public.chat_threads (user_id, updated_at desc);

drop trigger if exists set_updated_at on public.chat_threads;
create trigger set_updated_at before update on public.chat_threads
  for each row execute function public.set_updated_at();

-- RLS: 자기 행만 읽기·추가·수정·삭제. API는 서비스 키로 부르고 사용자 ID로 거른다
alter table public.chat_threads enable row level security;
drop policy if exists chat_threads_select_own on public.chat_threads;
drop policy if exists chat_threads_insert_own on public.chat_threads;
drop policy if exists chat_threads_update_own on public.chat_threads;
drop policy if exists chat_threads_delete_own on public.chat_threads;
create policy chat_threads_select_own on public.chat_threads for select to authenticated using (user_id = (select auth.uid()));
create policy chat_threads_insert_own on public.chat_threads for insert to authenticated with check (user_id = (select auth.uid()));
create policy chat_threads_update_own on public.chat_threads for update to authenticated
  using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()));
create policy chat_threads_delete_own on public.chat_threads for delete to authenticated using (user_id = (select auth.uid()));
revoke all on public.chat_threads from anon;
