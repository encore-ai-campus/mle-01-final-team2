-- 새 공고 알림 주기(매일 / 주 1회). 다시 실행해도 된다. 2026-12-27, 팀 검토 전.
-- 앞 마이그레이션(20261202000000_alerts.sql)의 alert_settings를 쓴다. 기존 사용자는 모두 지금과 같은 '매일'이다.
-- 적용: 앱이 쓰는 Supabase 프로젝트의 SQL Editor에 붙여 실행한다(담당자가 적용한다). 적용 전에도 앱은 '매일'로 그대로 돈다.
alter table public.alert_settings add column if not exists new_notice_frequency text not null default 'daily';
alter table public.alert_settings drop constraint if exists alert_settings_new_notice_frequency;
alter table public.alert_settings add constraint alert_settings_new_notice_frequency check (new_notice_frequency in ('daily', 'weekly'));
