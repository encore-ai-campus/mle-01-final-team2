// 예외 상태 화면 EX-01~06(화면설계서 §5). 고정 문구만 쓰고 모델이 문구를 쓰지 않는다.
// 상태 배지는 공고 판정 배지(조건 충족·미충족·확인 필요)와 다른 모양이다(v3.5 수정: 예외 배지가 판정처럼 보이지 않게).
import Link from "next/link";

type Code =
  | "NO_MATCH"
  | "NO_TOPIC_MATCH"
  | "INSUFFICIENT_PROFILE"
  | "REQ_UNPARSED"
  | "CHAIN_BROKEN"
  | "PII_BLOCKED"
  | "INJECTION_BLOCKED"
  | "OUT_OF_SCOPE"
  | "ROLE_DENIED"
  | "STALE_DATA"
  | "SERVICE_DEGRADED"
  | "OUTPUT_BLOCKED";

// 화면설계서 EX-01~06(18~23): 가운데 카드 하나에 ① 배지 ② 한 줄 제목 ③ 이유·범위 ④ 코드 ⑤ 다음 행동 버튼
const TITLE: Record<Code, string> = {
  NO_MATCH: "조건에 맞는 공고를 찾지 못했습니다",
  NO_TOPIC_MATCH: "질문한 주제에 맞는 공고를 찾지 못했습니다",
  INSUFFICIENT_PROFILE: "입력값이 부족해 판정을 보류했습니다",
  REQ_UNPARSED: "이 요건은 자동으로 판정하지 않았습니다",
  CHAIN_BROKEN: "이 요건은 자동으로 판정하지 않았습니다",
  PII_BLOCKED: "이 내용은 처리할 수 없습니다",
  INJECTION_BLOCKED: "이 내용은 처리할 수 없습니다",
  OUT_OF_SCOPE: "이 내용은 처리할 수 없습니다",
  ROLE_DENIED: "접근 권한이 없습니다",
  STALE_DATA: "일부 기능이 제한되어 있습니다",
  SERVICE_DEGRADED: "지금은 결과를 가져올 수 없습니다",
  OUTPUT_BLOCKED: "일부 기능이 제한되어 있습니다",
};

const T: Record<Code, { ex: string; badge: string; reason: string; next: string }> = {
  NO_MATCH: { ex: "EX-01", badge: "맞는 공고 없음", reason: "입력한 조건과 모집 중 공고를 지역 계층까지 넓혀 비교했지만 남은 공고가 없습니다.", next: "조건을 비우거나 바꿔 다시 찾거나, 마감 공고 포함을 켜 보세요." },
  NO_TOPIC_MATCH: { ex: "EX-01", badge: "질문에 맞는 공고 없음", reason: "조건에 맞는 공고는 있지만, 질문한 주제를 다루는 공고는 찾지 못했습니다. 관련 없는 공고를 억지로 보여 드리지 않았습니다.", next: "검색어를 지원 분야 낱말(예: 수출, 시제품, 채용)로 바꾸거나, 검색어를 비우고 조건에 맞는 공고 전체를 보세요." },
  INSUFFICIENT_PROFILE: { ex: "EX-02", badge: "정보 부족", reason: "판정에 필요한 값이 비어 있어 결론을 내지 않았습니다.", next: "조건별 검증 탭에서 '미입력' 항목을 채우고 다시 판정하세요." },
  REQ_UNPARSED: { ex: "EX-03", badge: "요건 해석 전", reason: "이 공고의 본문·첨부 자격 요건은 아직 사람이 검수하지 않아 자동 판정에 쓰지 않습니다.", next: "원문 탭이나 공고 원문에서 자격 요건을 직접 확인하세요." },
  CHAIN_BROKEN: { ex: "EX-03", badge: "근거 끊김", reason: "조건의 정의에서 법령까지 이어지는 연결이 없어 결론을 내지 않았습니다.", next: "공고 원문과 관련 법령을 직접 확인하세요." },
  PII_BLOCKED: { ex: "EX-04", badge: "입력 처리 불가", reason: "식별 정보(주민·사업자등록번호, 연락처, 이메일)로 보이는 값이 있어 보내지 않았습니다.", next: "그 값을 지우고 다시 보내세요. 판정에는 식별 정보가 필요 없습니다." },
  INJECTION_BLOCKED: { ex: "EX-04", badge: "입력 처리 불가", reason: "처리할 수 없는 지시가 들어 있습니다.", next: "공고·자격에 관한 질문으로 다시 써 주세요." },
  OUT_OF_SCOPE: { ex: "EX-04", badge: "입력 처리 불가", reason: "이 서비스가 다루지 않는 요청입니다(대리 신청, 선정 가능성 등).", next: "공고 찾기, 자격 확인, 공고 내용 질문을 이용하세요." },
  ROLE_DENIED: { ex: "EX-05", badge: "접근 권한 없음", reason: "운영자만 볼 수 있는 화면입니다.", next: "공고 찾기로 돌아가세요. 운영자라면 관리자 계정으로 로그인하세요." },
  STALE_DATA: { ex: "EX-06", badge: "일부 기능 제한", reason: "공고 수집이 늦어져 최신 공고가 빠졌을 수 있습니다.", next: "공고 원문에서 마감일과 변경 사항을 꼭 확인하세요." },
  SERVICE_DEGRADED: { ex: "EX-06", badge: "일부 기능 제한", reason: "서비스 서버가 응답하지 않아 결과를 가져오지 못했습니다. 입력한 조건은 그대로 있습니다.", next: "잠시 뒤 다시 시도하세요. 급하면 기업마당·K-Startup에서 공고를 직접 확인하세요." },
  OUTPUT_BLOCKED: { ex: "EX-06", badge: "일부 기능 제한", reason: "설명 문장에 확정 표현이 있어 내보내지 않았습니다.", next: "판정 결과와 조건별 검증표를 확인하세요." },
};

export const STATUS_CODES = Object.keys(T) as Code[];

export default function StatusScreen({ code, detail, action }: { code: Code; detail?: string; action?: React.ReactNode }) {
  const t = T[code];
  return (
    <section className="status-wrap" role="status" aria-live="polite">
      <div className="panel status-screen">
        <span className="ex-badge">{t.badge}</span>
        <h2 className="status-title">{TITLE[code]}</h2>
        <p className="status-sub">{t.reason}</p>
        {detail && <p className="status-sub">{detail}</p>}
        <p className="status-sub">
          <strong>다음 행동:</strong> {t.next}
        </p>
        {/* 예외 코드(EX-03 · REQ_UNPARSED 등)는 문의·오류 제보용이라 접어 둔다 */}
        <details className="status-code-wrap">
          <summary>자세히</summary>
          <code className="status-code">
            {t.ex} · {code}
          </code>
        </details>
        <div className="status-action">
          {action ??
            (code === "ROLE_DENIED" ? (
              <StatusActions items={[{ label: "홈으로", href: "/" }]} />
            ) : null)}
        </div>
      </div>
    </section>
  );
}

// 설계서 ③ 다음 행동 버튼. 첫 번째가 주 버튼이다. href면 링크, onClick이면 버튼, 둘 다 없으면 꺼진 버튼(title로 이유)
export type StatusAction = { label: string; href?: string; external?: boolean; onClick?: () => void; disabled?: boolean; title?: string };

export function StatusActions({ items }: { items: StatusAction[] }) {
  return (
    <div className="row status-actions">
      {items.map((a, i) => {
        const cls = i === 0 ? "primary" : "";
        if (a.href && !a.disabled)
          return a.external ? (
            <a key={a.label} className={`btn ${cls}`} href={a.href} target="_blank" rel="noreferrer">
              {a.label}
            </a>
          ) : (
            <Link key={a.label} className={`btn ${cls}`} href={a.href}>
              {a.label}
            </Link>
          );
        return (
          <button key={a.label} type="button" className={cls} onClick={a.onClick} disabled={a.disabled || !a.onClick} title={a.title}>
            {a.label}
          </button>
        );
      })}
    </div>
  );
}
