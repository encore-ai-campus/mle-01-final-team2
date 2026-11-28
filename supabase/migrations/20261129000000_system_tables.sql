-- 지원각 시스템 DB(Supabase Postgres). 다시 실행해도 된다.
-- 사용자 결정(2026-11-28, 팀 검토 전) X-6. 근거: 기초 설계 v3.8 §8 "Supabase 스키마(초안)", API 명세서 v0.1 §3·§7·§8·§9·§10.1
-- (제안) = 문서에 없는 컬럼. "변경:" = 설계 초안과 다르게 잡은 곳(이유는 docs/REVIEW_팀검토_주말임시결정과_남은결정_v0.1.md X-6).
-- 적용: 앱이 쓰는 Supabase 프로젝트의 SQL Editor에 붙여 실행하거나 `supabase db push`.
-- 로컬 시험: `bash supabase/tests/run_local.sh`(docker, pgvector Postgres에 auth 흉내를 두고 두 번 실행 + RLS 점검 29개).
-- 식별 정보(사업자등록번호·주민번호·연락처) 컬럼은 만들지 않는다.

create extension if not exists vector;    -- notice_chunks(아래, 차원 확정 뒤)
create extension if not exists pgcrypto;  -- gen_random_uuid

create or replace function public.set_updated_at() returns trigger
language plpgsql set search_path = public as $$
begin new.updated_at := now(); return new; end; $$;

-- 1) 사용자·역할 ------------------------------------------------------------
create table if not exists public.profiles (
  user_id    uuid primary key references auth.users(id) on delete cascade,
  role       text not null default 'user' check (role in ('user', 'admin')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now());

-- 로그인하면 role='user' 행을 만든다. 관리자 승격은 서비스 키 API만
create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (user_id, role) values (new.id, 'user')
  on conflict (user_id) do nothing;
  return new;
end; $$;
drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();
insert into public.profiles (user_id) select id from auth.users on conflict (user_id) do nothing;

create or replace function public.is_admin() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.profiles p where p.user_id = auth.uid() and p.role = 'admin');
$$;

-- 2) 동의 (API A-02) ---------------------------------------------------------
create table if not exists public.consents (
  user_id             uuid primary key references auth.users(id) on delete cascade,
  terms               boolean not null default false,
  privacy             boolean not null default false,
  store_conditions    boolean not null default false,
  store_conversations boolean not null default false,
  store_documents     boolean not null default false,
  terms_version       text,                             -- (제안)
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now());

-- 3) 저장한 조건 (API P-01). 변경: 설계 §8은 사용자당 1행, P-01은 이름 붙인 여러 조건 -------
create table if not exists public.user_conditions (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references auth.users(id) on delete cascade,
  name        text not null,
  kind        text not null check (kind in ('SUPPORT', 'BID')),
  conditions  jsonb not null,
  is_default  boolean not null default false,
  consent_at  timestamptz not null,
  expires_at  timestamptz,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  constraint user_conditions_is_object check (jsonb_typeof(conditions) = 'object'),
  constraint user_conditions_no_pii check (not (conditions ?| array[
    'business_no', 'business_registration_no', 'brn', 'rrn', 'resident_no',
    'phone', 'mobile', 'email', 'address', 'notice_answers'])));
create unique index if not exists uq_user_conditions_default on public.user_conditions (user_id, kind) where is_default;
create index if not exists idx_user_conditions_user on public.user_conditions (user_id, updated_at desc);

-- 4) 대화 (API H-02) ---------------------------------------------------------
create table if not exists public.conversations (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references auth.users(id) on delete cascade,
  title      text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now());
create index if not exists idx_conversations_user on public.conversations (user_id, updated_at desc);

create table if not exists public.messages (
  id               uuid primary key default gen_random_uuid(),
  conversation_id  uuid not null references public.conversations(id) on delete cascade,
  role             text not null check (role in ('user', 'assistant')),
  content          text,
  outcome          text check (outcome in ('answered', 'held', 'refused', 'degraded', 'failed')),
  reason_code      text check (reason_code in (
    'NO_MATCH', 'INSUFFICIENT_PROFILE', 'REQ_UNPARSED', 'CHAIN_BROKEN', 'STALE_DATA', 'OUT_OF_SCOPE',
    'PII_BLOCKED', 'INJECTION_BLOCKED', 'LEGAL_ADVICE', 'ROLE_DENIED', 'OUTPUT_BLOCKED', 'SERVICE_DEGRADED')),
  verdicts         jsonb,
  citations        jsonb,
  versions         jsonb,
  latency_ms       int,
  langfuse_trace_id text,
  created_at       timestamptz not null default now());
create index if not exists idx_messages_conv on public.messages (conversation_id, created_at);

-- 5) 신청 문서·양식 파일 (API §8, P1). 표 이름 (제안) ---------------------------
create table if not exists public.applications (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null references auth.users(id) on delete cascade,
  notice_id      text not null,
  document_type  text not null,
  evaluation_id  text,
  form_source    text not null check (form_source in ('AUTO', 'UPLOAD', 'DEFAULT_OUTLINE')),
  status         text not null default 'FORM_PENDING' check (status in ('FORM_PENDING', 'FORM_READY', 'DRAFTING', 'DRAFT')),
  temporary      boolean not null default false,
  expires_at     timestamptz,
  fields         jsonb not null default '[]'::jsonb,  -- (제안)
  form_changed   boolean not null default false,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  constraint applications_temp_expiry check (not temporary or expires_at is not null));
create index if not exists idx_applications_user on public.applications (user_id, updated_at desc);
create index if not exists idx_applications_expiry on public.applications (expires_at) where temporary;

create table if not exists public.application_forms (
  id               uuid primary key default gen_random_uuid(),
  application_id   uuid not null references public.applications(id) on delete cascade,
  user_id          uuid not null references auth.users(id) on delete cascade,
  file_name        text not null,
  format           text not null check (format in ('HWP', 'HWPX', 'PDF', 'DOCX')),
  size_bytes       bigint,                                                          -- (제안)
  storage_path     text not null,                                                   -- (제안)
  parse_status     text not null default 'PENDING' check (parse_status in ('PENDING', 'PARSED', 'FAILED')),  -- (제안)
  fields_detected  jsonb not null default '[]'::jsonb,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now());
create index if not exists idx_application_forms_app on public.application_forms (application_id);

-- 6) 수집 이력 (API M-01·M-02). 변경: 출처·상태는 API 표기(대문자), G2B 추가 ------------
create table if not exists public.ingest_runs (
  id            uuid primary key default gen_random_uuid(),
  source        text not null check (source in ('BIZINFO', 'KSTARTUP', 'G2B')),
  status        text not null check (status in ('RUNNING', 'SUCCESS', 'PARTIAL', 'FAILED')),
  started_at    timestamptz not null default now(),
  finished_at   timestamptz,
  counts        jsonb,
  steps         jsonb,                                                   -- (제안)
  error         text,
  triggered_by  uuid references auth.users(id) on delete set null,      -- (제안)
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now());
create index if not exists idx_ingest_runs_source_started on public.ingest_runs (source, started_at desc);
create unique index if not exists uq_ingest_runs_running on public.ingest_runs (source) where status = 'RUNNING';

-- 7) 요건 검수 큐 (API M-04). 변경: 지금 코드(queue.jsonl)의 공고 단위 행·상태값에 맞춤 ------
create table if not exists public.review_queue (
  id                     uuid primary key default gen_random_uuid(),
  notice_id              text not null,
  req_id                 text,
  extraction_run_id      uuid,
  schema_version         text not null,
  source_system          text not null check (source_system in ('BIZINFO', 'KSTARTUP', 'G2B')),
  source_field           text,
  source_text            text not null,
  source_hash            text not null,
  notice_meta            jsonb,                                          -- (제안)
  payload                jsonb not null,
  gold_conditions        jsonb not null default '[]'::jsonb,
  missed_condition_candidates jsonb not null default '[]'::jsonb,
  gold_logic_roots       jsonb not null default '[]'::jsonb,
  whole_notice_conditions_complete boolean not null default false,
  confidence             real,
  priority_rank          int,
  priority_reasons       text[],
  review_status          text not null default 'UNREVIEWED' check (review_status in ('UNREVIEWED', 'NEEDS_REVIEW', 'VERIFIED')),
  adjudication_status    text not null default 'PENDING'
                         check (adjudication_status in ('PENDING', 'REVIEWED_COMPLETE', 'CONFIRMED_NONE_IN_PROVIDED_TEXT')),
  reviewer               uuid references auth.users(id) on delete set null,
  reviewed_at            timestamptz,
  review_comment         text not null default '',
  stale_source           boolean not null default false,
  loaded_to_graph        boolean not null default false,
  created_at             timestamptz not null default now(),
  updated_at             timestamptz not null default now(),
  constraint review_queue_verified_has_reviewer check (review_status <> 'VERIFIED' or reviewed_at is not null));
create unique index if not exists uq_review_queue_target on public.review_queue (notice_id, coalesce(req_id, ''));
create index if not exists idx_review_queue_status on public.review_queue (review_status, priority_rank);

-- 8) 감사 로그 (API M-06). 추가만 가능. 질문·조건·공고 본문·이메일은 넣지 않는다 ------------
create table if not exists public.audit_logs (
  id           uuid primary key default gen_random_uuid(),
  actor_id     uuid,           -- 변경: FK 없음(사용자 삭제 시 cascade/set null이 추가 전용과 충돌)
  action       text not null,
  target_type  text,
  target_id    text,
  allowed      boolean not null,
  request_id   text,           -- (제안)
  created_at   timestamptz not null default now());
create index if not exists idx_audit_logs_created on public.audit_logs (created_at desc);
create index if not exists idx_audit_logs_actor on public.audit_logs (actor_id, created_at desc);

create or replace function public.audit_logs_append_only() returns trigger
language plpgsql set search_path = public as $$
begin raise exception 'audit_logs is append-only'; end; $$;
drop trigger if exists audit_logs_no_update_delete on public.audit_logs;
create trigger audit_logs_no_update_delete before update or delete on public.audit_logs
  for each row execute function public.audit_logs_append_only();
drop trigger if exists audit_logs_no_truncate on public.audit_logs;
create trigger audit_logs_no_truncate before truncate on public.audit_logs
  for each statement execute function public.audit_logs_append_only();

-- 9) 평가 결과 (API §10.1 O-02). 한 행 = 한 실행의 한 사례 --------------------------
create table if not exists public.eval_runs (
  id              uuid primary key default gen_random_uuid(),
  run_label       text not null,
  dataset         text,                -- (제안)
  system_variant  text not null,
  model_variant   text,
  prompt_version  text,
  schema_version  text,
  case_id         text not null,
  verdict         text check (verdict in ('ELIGIBLE', 'NOT_ELIGIBLE', 'NEEDS_CHECK')),
  reason_code     text,
  outcome         text,
  metrics         jsonb,
  created_at      timestamptz not null default now());
create index if not exists idx_eval_runs_label on public.eval_runs (run_label, created_at);

-- 10) notice_chunks(pgvector)는 임베딩 차원(ADR-1)이 정해진 뒤 만든다(설계 §8) ---------------

-- updated_at 트리거
do $$
declare t text;
begin
  foreach t in array array['profiles', 'consents', 'user_conditions', 'conversations',
                           'applications', 'application_forms', 'ingest_runs', 'review_queue'] loop
    execute format('drop trigger if exists set_updated_at on public.%I', t);
    execute format('create trigger set_updated_at before update on public.%I for each row execute function public.set_updated_at()', t);
  end loop;
end $$;

-- RLS ------------------------------------------------------------------------
alter table public.profiles enable row level security;
drop policy if exists profiles_select_own on public.profiles;
create policy profiles_select_own on public.profiles for select to authenticated using (user_id = (select auth.uid()));
revoke insert, update, delete on public.profiles from anon, authenticated;

do $$
declare t text;
begin
  foreach t in array array['consents', 'user_conditions', 'conversations', 'applications', 'application_forms'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('drop policy if exists %I on public.%I', t || '_select_own', t);
    execute format('drop policy if exists %I on public.%I', t || '_insert_own', t);
    execute format('drop policy if exists %I on public.%I', t || '_update_own', t);
    execute format('drop policy if exists %I on public.%I', t || '_delete_own', t);
    execute format('create policy %I on public.%I for select to authenticated using (user_id = (select auth.uid()))', t || '_select_own', t);
    execute format('create policy %I on public.%I for insert to authenticated with check (user_id = (select auth.uid()))', t || '_insert_own', t);
    execute format('create policy %I on public.%I for update to authenticated using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()))', t || '_update_own', t);
    execute format('create policy %I on public.%I for delete to authenticated using (user_id = (select auth.uid()))', t || '_delete_own', t);
    execute format('revoke all on public.%I from anon', t);
  end loop;
end $$;

-- 선택 동의가 있어야 저장
drop policy if exists user_conditions_insert_own on public.user_conditions;
create policy user_conditions_insert_own on public.user_conditions for insert to authenticated
  with check (user_id = (select auth.uid()) and consent_at is not null
              and exists (select 1 from public.consents c where c.user_id = (select auth.uid()) and c.store_conditions));
drop policy if exists conversations_insert_own on public.conversations;
create policy conversations_insert_own on public.conversations for insert to authenticated
  with check (user_id = (select auth.uid())
              and exists (select 1 from public.consents c where c.user_id = (select auth.uid()) and c.store_conversations));
drop policy if exists applications_insert_own on public.applications;
create policy applications_insert_own on public.applications for insert to authenticated
  with check (user_id = (select auth.uid())
              and (temporary or exists (select 1 from public.consents c where c.user_id = (select auth.uid()) and c.store_documents)));
drop policy if exists application_forms_insert_own on public.application_forms;
create policy application_forms_insert_own on public.application_forms for insert to authenticated
  with check (user_id = (select auth.uid())
              and exists (select 1 from public.applications a where a.id = application_id and a.user_id = (select auth.uid())));

-- messages: 사용자 메시지만 직접 추가, 답변·판정·인용은 API만, 수정 없음
alter table public.messages enable row level security;
drop policy if exists own_messages_select on public.messages;
drop policy if exists own_messages_insert on public.messages;
drop policy if exists own_messages_delete on public.messages;
create policy own_messages_select on public.messages for select to authenticated
  using (exists (select 1 from public.conversations c where c.id = conversation_id and c.user_id = (select auth.uid())));
create policy own_messages_insert on public.messages for insert to authenticated
  with check (role = 'user' and verdicts is null and citations is null
              and exists (select 1 from public.conversations c where c.id = conversation_id and c.user_id = (select auth.uid())));
create policy own_messages_delete on public.messages for delete to authenticated
  using (exists (select 1 from public.conversations c where c.id = conversation_id and c.user_id = (select auth.uid())));
revoke update on public.messages from anon, authenticated;
revoke all on public.messages from anon;

-- 운영·시스템 표: 정책 없음 + 권한 회수 = 서비스 키(API) 전용. 관리자 화면은 API를 거친다
do $$
declare t text;
begin
  foreach t in array array['ingest_runs', 'review_queue', 'audit_logs', 'eval_runs'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on public.%I from anon, authenticated', t);
  end loop;
end $$;
