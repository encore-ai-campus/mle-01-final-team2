-- 필수 서류 반년 갱신 알림(2026-12-29 멘토링, 팀 검토 전). 다시 실행해도 된다.
-- 앞 마이그레이션(20261202000000_alerts.sql, 20261227000000_alert_frequency.sql)의 표를 쓴다. 행은 바꾸지 않는다.
-- 기존 사용자는 모두 꺼짐이다(동의한 안내에 서류 알림이 없었다). 마이페이지 '메일 알림'에서 켠다.
-- 적용 전에도 앱과 메일은 그대로 돈다(서류 알림만 고를 수 없다).
alter table public.alert_settings add column if not exists doc_reminder boolean not null default false;
alter table public.alert_deliveries drop constraint if exists alert_deliveries_kind_check;
alter table public.alert_deliveries add constraint alert_deliveries_kind_check check (kind in ('DEADLINE', 'NEW_NOTICE', 'DOC_RENEW'));
