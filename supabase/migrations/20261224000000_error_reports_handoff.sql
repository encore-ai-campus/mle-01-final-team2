-- 채팅의 판단 유보·복구 실패를 사람 검수로 넘긴 행(AUTO_HANDOFF)을 error_reports에 받는다. 다시 실행해도 된다.
-- 20261222000000_error_reports.sql 다음에 적용한다. 적용 전에는 이 종류의 행이 서버 파일에만 남는다.
alter table public.error_reports drop constraint if exists error_reports_kind_check;
alter table public.error_reports add constraint error_reports_kind_check
  check (kind in ('REQ_PARSE', 'SOURCE_MISSING', 'VERDICT_WRONG', 'OTHER', 'AUTO_HANDOFF'));
