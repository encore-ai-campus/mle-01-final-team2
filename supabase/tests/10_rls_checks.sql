-- 마이그레이션 뒤 권한·제약을 확인한다. 하나라도 어긋나면 예외로 멈춘다.
\set ON_ERROR_STOP on
set client_min_messages = notice;
drop schema if exists t cascade;
create schema t;
grant usage on schema t to anon, authenticated, service_role;
create or replace function t.expect_fail(q text, what text) returns void language plpgsql as $$
begin
  begin execute q; exception when others then raise notice 'OK (막힘): %', what; return; end;
  raise exception 'FAIL: % 가 통과했다', what;
end $$;
create or replace function t.expect_count(q text, n int, what text) returns void language plpgsql as $$
declare c int;
begin execute 'select count(*) from (' || q || ') s' into c;
  if c <> n then raise exception 'FAIL: % = % (기대 %)', what, c, n; end if;
  raise notice 'OK: % = %', what, c;
end $$;
grant execute on function t.expect_fail(text, text) to anon, authenticated, service_role;
grant execute on function t.expect_count(text, int, text) to anon, authenticated, service_role;

-- 사용자 둘(가입 트리거가 profiles를 만든다)
insert into auth.users values ('00000000-0000-0000-0000-00000000000a', 'a@test.local'),
                              ('00000000-0000-0000-0000-00000000000b', 'b@test.local');
select t.expect_count($q$select 1 from public.profiles where role = 'user'$q$, 2, '가입 트리거로 만든 profiles');

-- 사용자 A
set role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000a', false);
select t.expect_count($q$select 1 from public.profiles$q$, 1, 'A가 보는 profiles(자기 것만)');
select t.expect_fail($q$update public.profiles set role = 'admin'$q$, '사용자가 자기 역할 올리기');
select t.expect_fail($q$insert into public.user_conditions (user_id, name, kind, conditions, consent_at)
  values (auth.uid(), '기본', 'SUPPORT', '{"region":"서울"}', now())$q$, '동의 없이 조건 저장');
insert into public.consents (user_id, terms, privacy, store_conditions) values (auth.uid(), true, true, true);
insert into public.user_conditions (user_id, name, kind, conditions, consent_at)
  values (auth.uid(), '기본', 'SUPPORT', '{"region":"서울"}', now());
select t.expect_fail($q$insert into public.user_conditions (user_id, name, kind, conditions, consent_at)
  values (auth.uid(), '번호', 'SUPPORT', '{"business_no":"x"}', now())$q$, '식별 정보 키가 든 조건');
select t.expect_fail($q$insert into public.user_conditions (user_id, name, kind, conditions, consent_at)
  values ('00000000-0000-0000-0000-00000000000b', '남의 것', 'SUPPORT', '{}', now())$q$, '남의 user_id로 저장');
select t.expect_fail($q$insert into public.conversations (user_id) values (auth.uid())$q$, '대화 저장 동의 없이 대화 만들기');
update public.consents set store_conversations = true;
insert into public.conversations (id, user_id) values ('00000000-0000-0000-0000-0000000000c1', auth.uid());
insert into public.messages (conversation_id, role, content) values ('00000000-0000-0000-0000-0000000000c1', 'user', '질문');
select t.expect_fail($q$insert into public.messages (conversation_id, role, content)
  values ('00000000-0000-0000-0000-0000000000c1', 'assistant', '가짜 답')$q$, '사용자가 답변 메시지 넣기');
select t.expect_fail($q$update public.messages set content = '수정'$q$, '메시지 수정');
select t.expect_fail($q$insert into public.applications (user_id, notice_id, document_type, form_source)
  values (auth.uid(), 'N:1', 'PLAN', 'AUTO')$q$, '문서 저장 동의 없이 신청 문서');
insert into public.applications (user_id, notice_id, document_type, form_source, temporary, expires_at)
  values (auth.uid(), 'N:1', 'PLAN', 'AUTO', true, now() + interval '1 day');
select t.expect_fail($q$select * from public.ingest_runs$q$, '사용자가 수집 이력 읽기');
select t.expect_fail($q$select * from public.review_queue$q$, '사용자가 검수 큐 읽기');
select t.expect_fail($q$insert into public.audit_logs (action, allowed) values ('x', true)$q$, '사용자가 감사 로그 쓰기');
select t.expect_fail($q$select public.is_admin()$q$, '사용자가 is_admin() RPC 실행(20261203 보안 강화)');

-- 알림(20261202000000_alerts.sql): 관심 공고·알림 설정은 자기 것만, 발송 기록은 서비스 키만
insert into public.saved_notices (user_id, notice_id) values (auth.uid(), 'BIZINFO:1');
select t.expect_fail($q$insert into public.saved_notices (user_id, notice_id) values (auth.uid(), 'BIZINFO:1')$q$, '같은 관심 공고 두 번');
select t.expect_fail($q$insert into public.saved_notices (user_id, notice_id)
  values ('00000000-0000-0000-0000-00000000000b', 'BIZINFO:1')$q$, '남의 user_id로 관심 공고 저장');
select t.expect_fail($q$update public.saved_notices set notice_id = 'BIZINFO:2'$q$, '관심 공고 수정');
select t.expect_fail($q$insert into public.alert_settings (user_id, email_enabled) values (auth.uid(), true)$q$, '동의 시각 없이 메일 알림 켜기');
select t.expect_fail($q$insert into public.alert_settings (user_id, deadline_days) values (auth.uid(), 31)$q$, '마감 알림 31일 전');
insert into public.user_conditions (id, user_id, name, kind, conditions, consent_at)
  values ('00000000-0000-0000-0000-0000000000d1', auth.uid(), '알림용', 'BID', '{"region":"서울"}', now());
insert into public.alert_settings (user_id, email_enabled, consent_at, new_notices, condition_id)
  values (auth.uid(), true, now(), true, '00000000-0000-0000-0000-0000000000d1');
update public.alert_settings set deadline_days = 7;
select t.expect_fail($q$update public.alert_settings set consent_at = null$q$, '메일 켠 채 동의 시각 지우기');
select t.expect_fail($q$select * from public.alert_deliveries$q$, '사용자가 발송 기록 읽기');
select t.expect_fail($q$insert into public.alert_deliveries (user_id, kind, notice_id, status)
  values (auth.uid(), 'DEADLINE', 'BIZINFO:1', 'SENT')$q$, '사용자가 발송 기록 쓰기');

-- 상담 이력(20261203100000_chat_threads.sql): 자기 것만, 모양 제약
insert into public.chat_threads (user_id, id, title, turns) values (auth.uid(), 't-1', '질문', '[{"id":"t-1"}]');
update public.chat_threads set title = '고친 질문';
select t.expect_fail($q$insert into public.chat_threads (user_id, id, title) values ('00000000-0000-0000-0000-00000000000b', 't-2', '남의 것')$q$, '남의 user_id로 상담 이력 저장');
select t.expect_fail($q$insert into public.chat_threads (user_id, id, turns) values (auth.uid(), 't-3', '{"a":1}')$q$, '배열이 아닌 상담 턴');
select t.expect_fail($q$insert into public.chat_threads (user_id, id) values (auth.uid(), 'bad id!')$q$, '형식이 틀린 상담 이력 ID');

-- 오류 제보(20261222000000_error_reports.sql): 서비스 키만 읽고 쓴다
select t.expect_fail($q$select * from public.error_reports$q$, '사용자가 오류 제보 읽기');
select t.expect_fail($q$insert into public.error_reports (report_id, created_at, notice_id, user_id, kind)
  values ('r_0123456789ab', now(), 'N:1', auth.uid(), 'OTHER')$q$, '사용자가 오류 제보 직접 쓰기');

-- 사용자 B는 A의 것을 못 본다
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000b', false);
select t.expect_count($q$select 1 from public.user_conditions$q$, 0, 'B가 보는 A의 조건');
select t.expect_count($q$select 1 from public.messages$q$, 0, 'B가 보는 A의 메시지');
select t.expect_count($q$select 1 from public.consents$q$, 0, 'B가 보는 A의 동의');
select t.expect_count($q$select 1 from public.saved_notices$q$, 0, 'B가 보는 A의 관심 공고');
select t.expect_count($q$select 1 from public.alert_settings$q$, 0, 'B가 보는 A의 알림 설정');
select t.expect_count($q$select 1 from public.chat_threads$q$, 0, 'B가 보는 A의 상담 이력');
select t.expect_fail($q$insert into public.alert_settings (user_id, condition_id)
  values (auth.uid(), '00000000-0000-0000-0000-0000000000d1')$q$, 'B가 A의 조건으로 알림 설정');

-- 로그인 안 한 사용자
reset role;
set role anon;
select t.expect_fail($q$select * from public.consents$q$, '익명이 동의 읽기');
select t.expect_fail($q$select * from public.user_conditions$q$, '익명이 조건 읽기');
select t.expect_fail($q$select * from public.messages$q$, '익명이 메시지 읽기');
select t.expect_fail($q$select * from public.saved_notices$q$, '익명이 관심 공고 읽기');
select t.expect_fail($q$select * from public.alert_settings$q$, '익명이 알림 설정 읽기');
select t.expect_fail($q$select * from public.alert_deliveries$q$, '익명이 발송 기록 읽기');
select t.expect_fail($q$select * from public.chat_threads$q$, '익명이 상담 이력 읽기');
select t.expect_fail($q$select * from public.error_reports$q$, '익명이 오류 제보 읽기');

-- 서비스 키(API)
reset role;
set role service_role;
insert into public.ingest_runs (source, status) values ('BIZINFO', 'RUNNING');
select t.expect_fail($q$insert into public.ingest_runs (source, status) values ('BIZINFO', 'RUNNING')$q$, '같은 출처 동시 수집 두 건');
insert into public.audit_logs (action, allowed) values ('admin.status', true);
insert into public.error_reports (report_id, created_at, notice_id, user_id, kind)
  values ('r_0123456789ab', now(), 'N:1', '00000000-0000-0000-0000-00000000000a', 'OTHER')
  on conflict (report_id) do update set status = 'RESOLVED';
select t.expect_fail($q$insert into public.error_reports (report_id, created_at, notice_id, kind)
  values ('r_0123456789ab', now(), 'N:1', 'OTHER')$q$, '같은 제보 두 번');
select t.expect_fail($q$insert into public.error_reports (report_id, created_at, notice_id, kind)
  values ('r_0123456789ac', now(), 'N:1', 'NOPE')$q$, '모르는 제보 종류');
insert into public.error_reports (report_id, created_at, notice_id, kind) values ('r_0123456789ad', now(), '', 'AUTO_HANDOFF');
select t.expect_count($q$select 1 from public.error_reports$q$, 2, '서비스 키가 보는 오류 제보');
select t.expect_fail($q$update public.audit_logs set allowed = false$q$, '감사 로그 수정');
select t.expect_fail($q$delete from public.audit_logs$q$, '감사 로그 삭제');
select t.expect_fail($q$insert into public.review_queue (notice_id, schema_version, source_system, source_text, source_hash, payload, review_status)
  values ('N:1', 'v1', 'BIZINFO', 't', 'h', '{}', 'VERIFIED')$q$, '검수 시각 없는 VERIFIED');
insert into public.messages (conversation_id, role, content, verdicts) values ('00000000-0000-0000-0000-0000000000c1', 'assistant', '답', '[]');
insert into public.alert_deliveries (user_id, kind, notice_id, status) values ('00000000-0000-0000-0000-00000000000a', 'DEADLINE', 'BIZINFO:1', 'SENT');
select t.expect_fail($q$insert into public.alert_deliveries (user_id, kind, notice_id, status)
  values ('00000000-0000-0000-0000-00000000000a', 'DEADLINE', 'BIZINFO:1', 'SENT')$q$, '같은 알림 두 번 기록');
insert into public.alert_deliveries (user_id, kind, notice_id, status) values ('00000000-0000-0000-0000-00000000000a', 'DOC_RENEW', 'DOC:vat:20260601:1', 'SENT');
select t.expect_fail($q$insert into public.alert_deliveries (user_id, kind, notice_id, status)
  values ('00000000-0000-0000-0000-00000000000a', 'WEEKLY', 'BIZINFO:1', 'SENT')$q$, '모르는 알림 종류');
delete from public.user_conditions where id = '00000000-0000-0000-0000-0000000000d1';
select t.expect_count($q$select 1 from public.alert_settings where condition_id is null and email_enabled$q$, 1, '조건을 지우면 알림 설정의 조건만 비움');
update public.profiles set role = 'admin' where user_id = '00000000-0000-0000-0000-00000000000a';
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000b', false);
select t.expect_count($q$select 1 where public.is_admin()$q$, 0, '서비스 키로 본 B는 관리자 아님');
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000a', false);
select t.expect_count($q$select 1 where public.is_admin()$q$, 1, '승격 뒤 A는 관리자(서비스 키로 확인)');
reset role;
set role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000a', false);
select t.expect_count($q$select 1 from public.messages$q$, 2, 'A가 보는 자기 대화 메시지(질문+답)');
reset role;

-- 탈퇴하면 개인 데이터도 지워지고 감사 로그는 남는다
delete from auth.users where id = '00000000-0000-0000-0000-00000000000a';
select t.expect_count($q$select 1 from public.user_conditions$q$, 0, '탈퇴 뒤 남은 조건');
select t.expect_count($q$select 1 from public.messages$q$, 0, '탈퇴 뒤 남은 메시지');
select t.expect_count($q$select 1 from public.saved_notices$q$, 0, '탈퇴 뒤 남은 관심 공고');
select t.expect_count($q$select 1 from public.alert_settings$q$, 0, '탈퇴 뒤 남은 알림 설정');
select t.expect_count($q$select 1 from public.alert_deliveries$q$, 0, '탈퇴 뒤 남은 발송 기록');
select t.expect_count($q$select 1 from public.chat_threads$q$, 0, '탈퇴 뒤 남은 상담 이력');
select t.expect_count($q$select 1 from public.audit_logs$q$, 1, '탈퇴 뒤에도 남는 감사 로그');
-- SECURITY DEFINER 함수 실행 권한(20261203000000_security_hardening.sql): anon·authenticated·PUBLIC은 못 부르고 서비스 키만
do $$
declare f regprocedure; r text;
begin
  for f in select p.oid::regprocedure from pg_proc p join pg_namespace n on n.oid = p.pronamespace
           where n.nspname = 'public' and p.proname in ('handle_new_user', 'is_admin', 'rls_auto_enable') loop
    foreach r in array array['anon', 'authenticated'] loop
      if has_function_privilege(r, f, 'execute') then raise exception 'FAIL: %이 % 를 실행할 수 있다', r, f; end if;
    end loop;
    if exists (select 1 from information_schema.routine_privileges
               where routine_schema = 'public' and routine_name = split_part(f::text, '(', 1) and grantee = 'PUBLIC') then
      raise exception 'FAIL: PUBLIC이 % 를 실행할 수 있다', f;
    end if;
    if not has_function_privilege('service_role', f, 'execute') then raise exception 'FAIL: service_role이 % 를 실행할 수 없다', f; end if;
    raise notice 'OK (막힘): anon·authenticated의 % 실행', f;
  end loop;
  if (select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace
      where n.nspname = 'public' and p.proname in ('handle_new_user', 'is_admin', 'rls_auto_enable')) < 3 then
    raise exception 'FAIL: 점검할 정의자 함수 3개가 다 있지 않다';
  end if;
end $$;
-- 필수 서류 버킷(user-documents): 자기 폴더만, 올리기는 서류 저장 동의가 있어야
insert into auth.users values ('00000000-0000-0000-0000-00000000000d', 'd@test.local'), ('00000000-0000-0000-0000-00000000000e', 'e@test.local');
select t.expect_count($q$select 1 from storage.buckets where id = 'user-documents' and not public and file_size_limit = 10485760$q$, 1, '서류 버킷은 비공개·10MB');
set role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000d', false);
select t.expect_fail($q$insert into storage.objects (bucket_id, name) values ('user-documents', '00000000-0000-0000-0000-00000000000d/1-a')$q$, '서류 저장 동의 없이 올리기');
insert into public.consents (user_id, store_documents) values (auth.uid(), true);
insert into storage.objects (bucket_id, name) values ('user-documents', '00000000-0000-0000-0000-00000000000d/1-a');
select t.expect_fail($q$insert into storage.objects (bucket_id, name) values ('user-documents', '00000000-0000-0000-0000-00000000000e/1-x')$q$, '남의 폴더에 올리기');
select t.expect_fail($q$insert into storage.objects (bucket_id, name) values ('user-documents', 'loose-file')$q$, '폴더 없이 올리기');
select t.expect_count($q$select 1 from storage.objects$q$, 1, 'A가 보는 서류');
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000e', false);
select t.expect_count($q$select 1 from storage.objects$q$, 0, 'B가 보는 A의 서류');
delete from storage.objects;  -- 정책상 B에게는 지울 것이 보이지 않는다
reset role;
select t.expect_count($q$select 1 from storage.objects$q$, 1, 'B가 지운 뒤 남은 A의 서류');
set role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000d', false);
delete from storage.objects;
reset role;
select t.expect_count($q$select 1 from storage.objects$q$, 0, 'A가 자기 서류 지우기');
-- 권한을 거둔 뒤에도 가입 트리거는 돈다
insert into auth.users values ('00000000-0000-0000-0000-00000000000c', 'c@test.local');
select t.expect_count($q$select 1 from public.profiles where user_id = '00000000-0000-0000-0000-00000000000c'$q$, 1, '권한 회수 뒤 가입 트리거');
drop schema t cascade;
\echo 'ALL RLS CHECKS PASSED'
