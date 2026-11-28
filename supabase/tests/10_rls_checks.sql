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
select t.expect_count($q$select 1 where public.is_admin()$q$, 0, 'A는 관리자 아님');

-- 사용자 B는 A의 것을 못 본다
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000b', false);
select t.expect_count($q$select 1 from public.user_conditions$q$, 0, 'B가 보는 A의 조건');
select t.expect_count($q$select 1 from public.messages$q$, 0, 'B가 보는 A의 메시지');
select t.expect_count($q$select 1 from public.consents$q$, 0, 'B가 보는 A의 동의');

-- 로그인 안 한 사용자
reset role;
set role anon;
select t.expect_fail($q$select * from public.consents$q$, '익명이 동의 읽기');
select t.expect_fail($q$select * from public.user_conditions$q$, '익명이 조건 읽기');
select t.expect_fail($q$select * from public.messages$q$, '익명이 메시지 읽기');

-- 서비스 키(API)
reset role;
set role service_role;
insert into public.ingest_runs (source, status) values ('BIZINFO', 'RUNNING');
select t.expect_fail($q$insert into public.ingest_runs (source, status) values ('BIZINFO', 'RUNNING')$q$, '같은 출처 동시 수집 두 건');
insert into public.audit_logs (action, allowed) values ('admin.status', true);
select t.expect_fail($q$update public.audit_logs set allowed = false$q$, '감사 로그 수정');
select t.expect_fail($q$delete from public.audit_logs$q$, '감사 로그 삭제');
select t.expect_fail($q$insert into public.review_queue (notice_id, schema_version, source_system, source_text, source_hash, payload, review_status)
  values ('N:1', 'v1', 'BIZINFO', 't', 'h', '{}', 'VERIFIED')$q$, '검수 시각 없는 VERIFIED');
insert into public.messages (conversation_id, role, content, verdicts) values ('00000000-0000-0000-0000-0000000000c1', 'assistant', '답', '[]');
update public.profiles set role = 'admin' where user_id = '00000000-0000-0000-0000-00000000000a';
reset role;
set role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000a', false);
select t.expect_count($q$select 1 where public.is_admin()$q$, 1, '승격 뒤 A는 관리자');
select t.expect_count($q$select 1 from public.messages$q$, 2, 'A가 보는 자기 대화 메시지(질문+답)');
reset role;

-- 탈퇴하면 개인 데이터도 지워지고 감사 로그는 남는다
delete from auth.users where id = '00000000-0000-0000-0000-00000000000a';
select t.expect_count($q$select 1 from public.user_conditions$q$, 0, '탈퇴 뒤 남은 조건');
select t.expect_count($q$select 1 from public.messages$q$, 0, '탈퇴 뒤 남은 메시지');
select t.expect_count($q$select 1 from public.audit_logs$q$, 1, '탈퇴 뒤에도 남는 감사 로그');
drop schema t cascade;
\echo 'ALL RLS CHECKS PASSED'
