-- 지원각 오류 제보(EX-03, 결정 R-1). 다시 실행해도 된다. 앞 마이그레이션(20261129000000_system_tables.sql)의 auth.users를 쓴다.
-- 지금은 서버 디스크(data/reviews/error_reports.jsonl)에만 있어 서버를 새로 만들면 사라진다. 이 표에 한 벌을 더 둔다(팀 검토 전).
-- 적용한 뒤 서버 .env에 REPORT_STORE=supabase를 넣으면 쓰기 시작한다. 표가 없으면 API는 지금처럼 파일에만 남긴다.
-- 이메일은 두지 않는다. 탈퇴하면 제보는 남고 user_id만 비운다(누가 보냈는지 지움).

create table if not exists public.error_reports (
  report_id     text primary key check (report_id ~ '^r_[0-9a-f]{12}$'),
  created_at    timestamptz not null,
  status        text not null default 'NEW' check (status in ('NEW', 'IN_REVIEW', 'RESOLVED', 'DISMISSED')),
  notice_id     text not null check (length(notice_id) <= 80),
  user_id       uuid references auth.users(id) on delete set null,
  kind          text not null check (kind in ('REQ_PARSE', 'SOURCE_MISSING', 'VERDICT_WRONG', 'OTHER')),
  message       text not null default '' check (length(message) <= 500),
  evaluation_id text check (length(evaluation_id) <= 80),
  reason_codes  jsonb not null default '[]'::jsonb check (jsonb_typeof(reason_codes) = 'array'),
  admin_note    text check (length(admin_note) <= 300),
  handled_by    text,
  handled_at    timestamptz,
  history       jsonb not null default '[]'::jsonb check (jsonb_typeof(history) = 'array'));
create index if not exists idx_error_reports_created on public.error_reports (created_at desc);
create index if not exists idx_error_reports_user on public.error_reports (user_id);

-- RLS: 정책을 두지 않는다. 서비스 키(API)만 읽고 쓴다. 사용자·익명은 자기 제보도 직접 못 읽는다(화면은 API를 거친다)
alter table public.error_reports enable row level security;
revoke all on public.error_reports from anon, authenticated;
grant select, insert, update, delete on public.error_reports to service_role;
