// 챗봇 캐릭터 '각이'(2026-12-15 사용자 결정, 팀 검토 전). 지원각 로고의 '각' 도장을 닮은 파란 도장 친구다.
// 도장 손잡이 + 두 줄 테두리(로고와 같은 모양) + 흰 얼굴판. 표정은 mood로 바꾼다:
//   idle 기본 · happy 인사·답변 끝 · thinking 찾는 중 · sorry 오류
// 그림만 있는 장식이라 화면 읽기 프로그램에는 숨긴다(이름은 옆 글자로 읽힌다).
export type GakiMood = "idle" | "happy" | "thinking" | "sorry";

export default function Gaki({ mood = "idle", size = 40, className = "" }: { mood?: GakiMood; size?: number; className?: string }) {
  return (
    <svg className={`gaki gaki-${mood} ${className}`.trim()} width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" focusable="false">
      {/* 바닥 그림자 */}
      <ellipse className="gaki-shadow" cx="32" cy="60" rx="17" ry="2.6" />
      <g className="gaki-body">
        {/* 도장 손잡이 */}
        <rect className="gaki-knob" x="23" y="4" width="18" height="11" rx="5" />
        <circle className="gaki-knob-top" cx="32" cy="5.5" r="3.2" />
        {/* 팔(인사할 때 오른팔을 든다) */}
        <ellipse className="gaki-arm gaki-arm-l" cx="9" cy="39" rx="4" ry="5.5" />
        <ellipse className="gaki-arm gaki-arm-r" cx="55" cy="39" rx="4" ry="5.5" />
        {/* 몸: 로고처럼 두 줄 테두리 */}
        <rect className="gaki-main" x="9" y="13" width="46" height="44" rx="14" />
        <rect className="gaki-ring" x="12.5" y="16.5" width="39" height="37" rx="11" />
        {/* 얼굴판 */}
        <rect className="gaki-face" x="16" y="21" width="32" height="27" rx="9" />
        {/* 볼 */}
        <ellipse className="gaki-cheek" cx="21.5" cy="39.5" rx="3" ry="1.9" />
        <ellipse className="gaki-cheek" cx="42.5" cy="39.5" rx="3" ry="1.9" />
        {/* 눈 */}
        {mood === "happy" ? (
          <g className="gaki-eyes">
            <path d="M23.5 34.5q3-4 6 0" />
            <path d="M34.5 34.5q3-4 6 0" />
          </g>
        ) : mood === "sorry" ? (
          <g className="gaki-eyes">
            <path d="M23.5 32.8l5 -1.8" />
            <path d="M40.5 32.8l-5 -1.8" />
            <circle cx="27" cy="35.6" r="1.9" />
            <circle cx="37" cy="35.6" r="1.9" />
          </g>
        ) : (
          <g className={`gaki-eyes gaki-blink${mood === "thinking" ? " gaki-look-up" : ""}`}>
            <ellipse cx="26.5" cy="33.5" rx="2.4" ry="3" />
            <ellipse cx="37.5" cy="33.5" rx="2.4" ry="3" />
            <circle className="gaki-glint" cx="27.4" cy="32.3" r="0.8" />
            <circle className="gaki-glint" cx="38.4" cy="32.3" r="0.8" />
          </g>
        )}
        {/* 입 */}
        {mood === "sorry" ? (
          <path className="gaki-mouth" d="M29 42.5q3-2.4 6 0" />
        ) : mood === "thinking" ? (
          <ellipse className="gaki-mouth-o" cx="32" cy="41.5" rx="1.7" ry="1.4" />
        ) : (
          <path className="gaki-mouth" d={mood === "happy" ? "M28 40q4 4.5 8 0" : "M29 40.5q3 2.8 6 0"} />
        )}
      </g>
      {/* 생각 중 말풍선 점 */}
      {mood === "thinking" && (
        <g className="gaki-think">
          <circle cx="52" cy="14" r="1.8" />
          <circle cx="57" cy="9" r="2.4" />
          <circle cx="62" cy="3.5" r="1.4" />
        </g>
      )}
    </svg>
  );
}
