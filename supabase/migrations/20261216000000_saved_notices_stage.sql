-- 관심 공고 신청 단계·메모(2026-12-16 사용자 결정, 팀 검토 전).
-- saved_notices에 보조 컬럼 2개만 더한다. 다른 컬럼·데이터·정책·권한은 바꾸지 않는다.
-- 둘 다 비어 있을 수 있고 기본값이 없어서, 기존 행은 그대로 NULL이다(화면은 NULL을 '저장' 단계로 본다).
-- 다시 실행해도 된다(if not exists).
alter table public.saved_notices
  add column if not exists stage text
    constraint saved_notices_stage_check check (stage is null or stage in ('saved', 'preparing', 'submitted', 'selected', 'rejected')),
  add column if not exists memo text
    constraint saved_notices_memo_check check (memo is null or char_length(memo) <= 300);

comment on column public.saved_notices.stage is '신청 단계: saved 저장 · preparing 준비 중 · submitted 제출 완료 · selected 선정 · rejected 미선정. NULL이면 저장';
comment on column public.saved_notices.memo is '사용자 메모(300자까지)';
