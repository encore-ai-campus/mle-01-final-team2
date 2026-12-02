-- 지원각 알림: 관심 공고(서버 저장)·알림 설정·발송 기록. 다시 실행해도 된다.
-- 사용자 결정(2026-12-02, 팀 검토 전): PR #161의 브라우저(localStorage) 전용 관심 공고·저장 조건을 서버 알림으로 넓힌다.
-- 앞 마이그레이션(20261129000000_system_tables.sql)의 auth.users·user_conditions·set_updated_at()을 쓴다.
-- 적용: 앱이 쓰는 Supabase 프로젝트의 SQL Editor에 붙여 실행하거나 `supabase db push`(담당자가 적용한다).
-- 로컬 시험: `bash supabase/tests/run_local.sh`(migrations/*.sql을 이름 순서로 두 번씩 실행 + RLS 점검).
-- 이메일 주소 등 식별 정보 컬럼은 만들지 않는다. 받는 주소는 보낼 때 auth.users에서 서비스 키로 읽는다(tools/send_alerts.py).

-- 1) 관심 공고(★). 공고 제목·마감일은 저장하지 않고 API가 공고 데이터에서 붙인다 ------------------
create table if not exists public.saved_notices (
  user_id    uuid not null references auth.users(id) on delete cascade,
  notice_id  text not null check (length(notice_id) between 1 and 200),
  created_at timestamptz not null default now(),
  primary key (user_id, notice_id));
create index if not exists idx_saved_notices_notice on public.saved_notices (notice_id);

-- 2) 알림 설정(사용자당 1행). 메일을 켜려면 동의 시각이 있어야 한다 --------------------------------
create table if not exists public.alert_settings (
  user_id       uuid primary key references auth.users(id) on delete cascade,
  email_enabled boolean not null default false,
  deadline_days int not null default 3 check (deadline_days between 1 and 30),
  new_notices   boolean not null default false,
  condition_id  uuid references public.user_conditions(id) on delete set null,
  consent_at    timestamptz,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  constraint alert_settings_email_consent check (not email_enabled or consent_at is not null));
create index if not exists idx_alert_settings_enabled on public.alert_settings (user_id) where email_enabled;

drop trigger if exists set_updated_at on public.alert_settings;
create trigger set_updated_at before update on public.alert_settings
  for each row execute function public.set_updated_at();

-- 3) 발송 기록. 같은 사용자·종류·공고는 한 번만(실패는 다음 실행에서 다시 보내고 행을 덮어쓴다) ------
create table if not exists public.alert_deliveries (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references auth.users(id) on delete cascade,
  kind       text not null check (kind in ('DEADLINE', 'NEW_NOTICE')),
  notice_id  text not null,
  sent_at    timestamptz not null default now(),
  status     text not null check (status in ('SENT', 'FAILED', 'SKIPPED')),
  constraint uq_alert_deliveries unique (user_id, kind, notice_id));
create index if not exists idx_alert_deliveries_user_kind on public.alert_deliveries (user_id, kind, sent_at desc);

-- RLS ------------------------------------------------------------------------
-- 관심 공고: 자기 행만 읽기·추가·삭제(수정할 컬럼이 없다)
alter table public.saved_notices enable row level security;
drop policy if exists saved_notices_select_own on public.saved_notices;
drop policy if exists saved_notices_insert_own on public.saved_notices;
drop policy if exists saved_notices_delete_own on public.saved_notices;
create policy saved_notices_select_own on public.saved_notices for select to authenticated using (user_id = (select auth.uid()));
create policy saved_notices_insert_own on public.saved_notices for insert to authenticated with check (user_id = (select auth.uid()));
create policy saved_notices_delete_own on public.saved_notices for delete to authenticated using (user_id = (select auth.uid()));
revoke all on public.saved_notices from anon;
revoke update on public.saved_notices from authenticated;

-- 알림 설정: 자기 행만. 고른 조건도 자기 것이어야 한다
alter table public.alert_settings enable row level security;
drop policy if exists alert_settings_select_own on public.alert_settings;
drop policy if exists alert_settings_insert_own on public.alert_settings;
drop policy if exists alert_settings_update_own on public.alert_settings;
drop policy if exists alert_settings_delete_own on public.alert_settings;
create policy alert_settings_select_own on public.alert_settings for select to authenticated using (user_id = (select auth.uid()));
create policy alert_settings_insert_own on public.alert_settings for insert to authenticated
  with check (user_id = (select auth.uid())
              and (condition_id is null or exists (select 1 from public.user_conditions c
                                                   where c.id = condition_id and c.user_id = (select auth.uid()))));
create policy alert_settings_update_own on public.alert_settings for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid())
              and (condition_id is null or exists (select 1 from public.user_conditions c
                                                   where c.id = condition_id and c.user_id = (select auth.uid()))));
create policy alert_settings_delete_own on public.alert_settings for delete to authenticated using (user_id = (select auth.uid()));
revoke all on public.alert_settings from anon;

-- 발송 기록: 시스템 표. 정책 없음 + 권한 회수 = 서비스 키(발송 도구) 전용
alter table public.alert_deliveries enable row level security;
revoke all on public.alert_deliveries from anon, authenticated;
