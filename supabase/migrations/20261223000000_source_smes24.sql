-- 출처에 중소벤처24(SMES24)를 더한다(2026-12-23 사용자 결정·팀 검토 전). 다시 실행해도 된다. 있는 행은 바꾸지 않는다.
-- 서버에서 SMES24_ENABLED=1을 켜기 전에 적용한다. 먼저 켜면 검수 큐 적재가 출처 제약에 걸려 실패한다.
alter table public.ingest_runs drop constraint if exists ingest_runs_source_check;
alter table public.ingest_runs add constraint ingest_runs_source_check check (source in ('BIZINFO', 'KSTARTUP', 'G2B', 'SMES24'));
alter table public.review_queue drop constraint if exists review_queue_source_system_check;
alter table public.review_queue add constraint review_queue_source_system_check check (source_system in ('BIZINFO', 'KSTARTUP', 'G2B', 'SMES24'));
