-- 마이페이지 '필수 서류' 보관함(사용자 결정 2026-12-03, 팀 검토 전). 다시 실행해도 된다.
-- 비공개 Storage 버킷 user-documents. 파일 경로는 '<사용자 ID>/<올린 시각>-<원래 이름 base64url>' 이라 새 표가 없다.
-- 브라우저가 로그인 토큰으로 Supabase Storage에 직접 올리고 받는다(API 서버를 거치지 않는다). 그래서 RLS가 유일한 문이다:
--   - 자기 폴더(첫 경로 조각 = auth.uid())만 보고 지운다.
--   - 올리기는 서류 저장 동의(consents.store_documents)가 있어야 한다(applications 표 정책과 같은 규칙).
--   - 덮어쓰기(update) 정책은 두지 않는다. 고치려면 지우고 다시 올린다.
-- 크기 10MB, 형식은 PDF·HWP·HWPX·DOCX·JPG·PNG만. 브라우저가 형식을 비워 보내지 않게 화면에서 확장자로 contentType을 정한다.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('user-documents', 'user-documents', false, 10485760,
        array['application/pdf', 'application/x-hwp', 'application/haansofthwp', 'application/vnd.hancom.hwp',
              'application/hwp+zip', 'application/vnd.hancom.hwpx',
              'application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'image/jpeg', 'image/png'])
on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit,
                               allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists user_documents_select_own on storage.objects;
create policy user_documents_select_own on storage.objects for select to authenticated
  using (bucket_id = 'user-documents' and (storage.foldername(name))[1] = (select auth.uid())::text);
drop policy if exists user_documents_insert_own on storage.objects;
create policy user_documents_insert_own on storage.objects for insert to authenticated
  with check (bucket_id = 'user-documents' and (storage.foldername(name))[1] = (select auth.uid())::text
              and exists (select 1 from public.consents c where c.user_id = (select auth.uid()) and c.store_documents));
drop policy if exists user_documents_delete_own on storage.objects;
create policy user_documents_delete_own on storage.objects for delete to authenticated
  using (bucket_id = 'user-documents' and (storage.foldername(name))[1] = (select auth.uid())::text);
