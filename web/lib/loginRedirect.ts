// 로그인 뒤 이동(2026-12-16). 로그인 화면은 계정·로그아웃 화면도 겸하므로, 막 로그인했을 때만 홈으로 보낸다.

/** 로그인 링크·Google에서 막 돌아왔는지. 첫 화면을 그릴 때 한 번만 본다(supabase-js가 곧 주소의 토큰을 지운다) */
export function arrivedFromLogin(hash: string, search: string, pending: boolean): boolean {
  return pending || /(^|[#&])access_token=/.test(hash) || /[?&]code=/.test(search);
}
