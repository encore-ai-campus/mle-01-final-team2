-- 백업·복원 실습용 가짜 행. 실제 사람·기업·공고 내용은 없다. run_backup_drill.sh가 빈 로컬 DB에만 넣는다.
-- 검수 큐는 운영 규모(5,288건)에 맞춰 시간을 잰다. 특수 문자(탭·줄바꿈·역슬래시·따옴표·이모지)와 NULL·빈 문자열도 섞는다.
\set ON_ERROR_STOP on
set client_min_messages = warning;
create or replace function pg_temp.u(n int) returns uuid language sql immutable as $$ select ('00000000-0000-0000-0000-' || lpad(n::text, 12, '0'))::uuid $$;

insert into auth.users select pg_temp.u(i), 'user' || i || '@test.local' from generate_series(1, 50) i;
insert into auth.identities select pg_temp.u(1000 + i), pg_temp.u(i), 'google', 'fake-' || i from generate_series(1, 50) i;
update public.profiles set role = 'admin' where user_id = pg_temp.u(1);
insert into public.consents (user_id, terms, privacy, store_conditions, store_conversations, store_documents)
  select pg_temp.u(i), true, true, true, i % 2 = 0, i % 3 = 0 from generate_series(1, 50) i;
insert into public.user_conditions (id, user_id, name, kind, conditions, is_default, consent_at)
  select pg_temp.u(2000 + i), pg_temp.u(i), E'조건\t' || i || E'\n둘째 줄 \\ "따옴표" 😀', case when i % 2 = 0 then 'BID' else 'SUPPORT' end,
         jsonb_build_object('region', '서울', 'note', E'a\\b\n"c"', 'employees', i), true, now() from generate_series(1, 50) i;
insert into public.conversations (id, user_id, title) select pg_temp.u(3000 + i), pg_temp.u(i), case when i % 5 = 0 then null when i % 5 = 1 then '' else '\N' end from generate_series(1, 50) i;
insert into public.messages (conversation_id, role, content, outcome, verdicts, latency_ms)
  select pg_temp.u(3001 + i % 50), case when i % 2 = 0 then 'user' else 'assistant' end, '가짜 메시지 ' || i, case when i % 2 = 0 then null else 'answered' end, '[{"v":1.10}]', i
  from generate_series(1, 400) i;
insert into public.applications (id, user_id, notice_id, document_type, form_source, fields) select pg_temp.u(4000 + i), pg_temp.u(i), 'TEST:' || i, 'PLAN', 'AUTO', '[{"q":"가짜"}]' from generate_series(1, 20) i;
insert into public.application_forms (application_id, user_id, file_name, format, storage_path) select pg_temp.u(4000 + i), pg_temp.u(i), 'fake.hwp', 'HWP', 'fake/' || i from generate_series(1, 20) i;
insert into public.ingest_runs (source, status, counts, triggered_by) select (array['BIZINFO', 'KSTARTUP', 'G2B'])[1 + i % 3], 'SUCCESS', jsonb_build_object('n', i), pg_temp.u(1) from generate_series(1, 90) i;
insert into public.review_queue (notice_id, req_id, schema_version, source_system, source_text, source_hash, payload, confidence, priority_reasons, review_status, reviewer, reviewed_at, review_comment)
  select 'TEST:' || i, 'r' || i, 'v1', 'BIZINFO', repeat('가짜 공고 문장 ' || md5(i::text) || E'\n', 20), md5(i::text), jsonb_build_object('text', repeat(md5(i::text), 10)),
         (i % 100) / 7.0, array['a', '콤마,따옴표"', null], case when i <= 43 then 'VERIFIED' else 'UNREVIEWED' end,
         case when i <= 43 then pg_temp.u(1) end, case when i <= 43 then now() end, case when i <= 43 then '가짜 검수' else '' end
  from generate_series(1, 5288) i;
insert into public.audit_logs (actor_id, action, allowed) select pg_temp.u(1), 'fake.' || i, i % 9 <> 0 from generate_series(1, 300) i;
insert into public.eval_runs (run_label, system_variant, case_id, metrics) select 'fake', 'x', i::text, '{"f1":0.5}' from generate_series(1, 100) i;
insert into public.saved_notices (user_id, notice_id, stage, memo) select pg_temp.u(i), 'TEST:' || i, null, '메모' from generate_series(1, 50) i;
insert into public.alert_settings (user_id, email_enabled, consent_at, condition_id) select pg_temp.u(i), true, now(), pg_temp.u(2000 + i) from generate_series(1, 50) i;
insert into public.alert_deliveries (user_id, kind, notice_id, status) select pg_temp.u(i), 'DEADLINE', 'TEST:' || i, 'SENT' from generate_series(1, 50) i;
insert into public.chat_threads (user_id, id, title, turns) select pg_temp.u(i), 't-' || i, '가짜 상담', '[{"id":"t"}]' from generate_series(1, 50) i;
insert into public.dense_index_sets (model, dim, max_chars) values ('fake', 3, 100);
insert into public.dense_vectors (model, chunk_id, sha, embedding) select 'fake', i::text, 's', '[1,2,3]' from generate_series(1, 100) i;
insert into storage.objects (bucket_id, name) select 'user-documents', pg_temp.u(i) || '/fake' from generate_series(1, 7) i;
