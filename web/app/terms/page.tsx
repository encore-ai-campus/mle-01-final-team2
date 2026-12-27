// 서비스 이용 안내(필수 동의의 '전체 보기'). 법률 검토를 받은 약관이 아니다. 뜻이 바뀌면 web/lib/consent.ts와 api/dependencies/consent.py의 판을 함께 올린다.
import Link from "next/link";

import { CONSENT_VERSION } from "@/lib/consent";

export const metadata = { title: "서비스 이용 안내(초안) · 지원각" };

export default function TermsPage() {
  return (
    <main className="legal" style={{ margin: "24px auto", padding: "0 16px" }}>
      <h1>
        서비스 이용 안내 <span className="draft-badge">초안 · 팀 검토 전</span>
      </h1>
      <p className="muted">지원각은 팀 &lsquo;근거 it&rsquo;의 교육용 프로젝트입니다. 이 글은 법률 검토를 받은 약관이 아닙니다. 판: {CONSENT_VERSION}</p>

      <h2>1. 무엇을 해 주는 서비스인가요</h2>
      <p>공개된 정부 지원사업 공고를 모아, 넣은 기업 조건과 견주어 신청 자격을 알려 주고 신청 준비를 돕습니다. 이용료는 없습니다.</p>

      <h2>2. 꼭 알아 두세요</h2>
      <ul>
        <li>자격 판정은 참고용입니다. 신청할 수 있다거나 선정된다는 것을 보장하지 않습니다.</li>
        <li>공고는 바뀔 수 있고 수집이 늦을 수 있습니다. 신청 전에 공고 원문과 담당 기관에서 꼭 확인하세요.</li>
        <li>챗봇 답변과 신청서 예시 글은 AI가 만든 것이라 틀릴 수 있습니다. 내기 전에 직접 고치고 확인하세요.</li>
        <li>신청과 메일 보내기는 사용자가 직접 합니다. 지원각이 대신 신청하거나 제출하지 않습니다.</li>
      </ul>

      <h2>3. 이렇게 써 주세요</h2>
      <ul>
        <li>주민등록번호, 계좌 번호, 비밀번호는 넣지 마세요.</li>
        <li>다른 회사의 정보나 서류를 허락 없이 올리지 마세요.</li>
      </ul>

      <h2>4. 동의와 그만두기</h2>
      <p>
        로그인 기능은 이 안내와 <Link href="/privacy">개인정보 수집·이용</Link>에 동의한 뒤에 쓸 수 있습니다. 동의하지 않아도 로그인 없이 볼 수 있는 화면은
        그대로 쓸 수 있습니다. 그만두고 싶으면 <Link href="/my/account">마이페이지 계정</Link>에서 언제든 탈퇴할 수 있습니다.
      </p>
      <p>교육용 프로젝트라 미리 알리고 서비스를 멈출 수 있습니다. 필요한 내용은 따로 보관해 주세요.</p>
    </main>
  );
}
