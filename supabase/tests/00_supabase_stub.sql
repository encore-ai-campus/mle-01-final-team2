-- 로컬 시험용: Supabase가 미리 만들어 두는 것(auth 스키마·역할·기본 권한)만 흉내 낸다. 실제 프로젝트에는 적용하지 않는다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon nologin noinherit; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated nologin noinherit; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role nologin noinherit bypassrls; end if;
end $$;
grant anon, authenticated, service_role to postgres;

create schema if not exists auth;
create table if not exists auth.users (id uuid primary key, email text);
create or replace function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
grant usage on schema auth to anon, authenticated, service_role;
grant execute on function auth.uid() to anon, authenticated, service_role;

grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant all on functions to anon, authenticated, service_role;
alter default privileges in schema public grant all on sequences to anon, authenticated, service_role;

-- 실제 프로젝트에만 있는 정의자 함수(Supabase 보안 점검기가 알린 rls_auto_enable)를 흉내 낸다. 보안 강화 마이그레이션이 이 함수도 막는지 본다
create or replace function public.rls_auto_enable() returns event_trigger
language plpgsql security definer set search_path = public as $$ begin null; end; $$;
