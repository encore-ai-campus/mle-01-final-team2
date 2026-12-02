-- 보안 점검(2026-12-02, docs/SECURITY_점검보고서_v0.1.md S-1): SECURITY DEFINER 함수를 RPC로 부르지 못하게 한다. 다시 실행해도 된다.
-- Supabase 보안 점검기(advisor)가 알린 것: public.handle_new_user(), public.is_admin(), public.rls_auto_enable()을
-- anon·authenticated가 /rest/v1/rpc/<이름>으로 실행할 수 있다. 정의자 권한으로 도는 함수라 밖에서 부를 일이 없게 막는다.
--
-- - handle_new_user(): auth.users 가입 트리거 함수. 트리거는 함수 EXECUTE 권한 없이도 돈다(트리거는 표 주인 권한으로 부른다).
-- - is_admin(): 지금 RLS 정책 어디에서도 쓰지 않는다(관리자 확인은 API 허용 목록, api/dependencies/auth.py). 서비스 키만 남긴다.
--   나중에 정책에서 is_admin()을 쓰려면 authenticated EXECUTE를 다시 주거나(정책은 부르는 사람 권한으로 함수를 실행한다),
--   정책 안에서 (select role from public.profiles ...)를 직접 쓴다. 사용자 결정(2026-12-02, 팀 검토 전)
-- - rls_auto_enable(): 우리 마이그레이션에는 없고 실제 프로젝트에만 있다(대시보드에서 만든 이벤트 트리거 함수로 보인다).
--   있으면 같은 방식으로 막는다. 이벤트 트리거도 함수 EXECUTE 권한 없이 돈다.
-- 함수 인자 모양을 몰라도 되게 pg_proc에서 이름으로 찾아 모든 겹침(overload)에 적용한다.
-- 적용: 실제 프로젝트에는 리드가 SQL Editor나 `supabase db push`로 적용한다. 로컬 시험: bash supabase/tests/run_local.sh

do $$
declare f regprocedure;
begin
  for f in
    select p.oid::regprocedure
    from pg_proc p join pg_namespace n on n.oid = p.pronamespace
    where n.nspname = 'public' and p.proname in ('handle_new_user', 'is_admin', 'rls_auto_enable')
  loop
    execute format('revoke execute on function %s from public, anon, authenticated', f);
    if exists (select 1 from pg_roles where rolname = 'service_role') then
      execute format('grant execute on function %s to service_role', f);
    end if;
  end loop;
end $$;
