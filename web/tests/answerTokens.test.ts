// 설명 문장 조각 나누기(lib/chat answerTokens). 2026-12-05 운영 챗봇 시험에서 용어 정의 설명에 "?"가,
// 자격 판정 설명에 `**`·"- " 기호가 그대로 보인 문제의 회귀 시험.
import { describe, expect, it } from "vitest";

import { answerTokens, type AnswerToken } from "@/lib/chat";

const plain = (ts: AnswerToken[]) => ts.map((t) => (t.kind === "text" || t.kind === "strong" ? t.text : `<${t.kind}>`)).join("");

describe("answerTokens", () => {
  it("검색 근거와 맞는 id만 번호로, 용어 정의는 '정의'로, 나머지 id는 숨긴다", () => {
    const ids = new Set(["KS_1#apply:0"]);
    const ts = answerTokens("대상은 중소기업입니다 [KS_1#apply:0]. 정의는 원문을 보세요 [def#중소기업]. 업력 조건입니다 [C#biz_age].", ids);
    expect(ts).toContainEqual({ kind: "cite", id: "KS_1#apply:0" });
    expect(ts).toContainEqual({ kind: "def", term: "중소기업" });
    expect(ts.some((t) => t.kind === "cite" && t.id === "C#biz_age")).toBe(false);
    expect(plain(ts)).toBe("대상은 중소기업입니다 <cite>. 정의는 원문을 보세요 <def>. 업력 조건입니다.");
  });

  it("이름에 빈칸이 있는 용어도 '정의'로 바꾼다", () => {
    const ts = answerTokens("한 사람이 운영합니다 [def#1인 창조기업]. 둘로 나뉩니다 [ def#소기업과 중기업의 구분 ].", new Set());
    expect(ts).toContainEqual({ kind: "def", term: "1인 창조기업" });
    expect(plain(ts)).toBe("한 사람이 운영합니다 <def>. 둘로 나뉩니다 <def>.");
  });

  it("굵게 표시는 strong으로 바꾸고 기호는 남기지 않는다", () => {
    const ts = answerTokens("- **명지전문대학 창업보육센터**: 신청자 유형을 확인해 주세요.", new Set());
    expect(ts).toContainEqual({ kind: "strong", text: "명지전문대학 창업보육센터" });
    expect(plain(ts)).not.toContain("**");
  });

  it("문장 사이에 붙어 온 '- ' 목록은 줄을 바꿔 '• '로 보인다", () => {
    const out = plain(answerTokens("확정하기 어렵습니다. - **가 공고**: 확인 필요. - **나 공고**: 원문 확인.", new Set()));
    expect(out).toBe("확정하기 어렵습니다.\n• 가 공고: 확인 필요.\n• 나 공고: 원문 확인.");
  });

  it("숫자 범위의 '-'나 문장 가운데 하이픈은 건드리지 않는다", () => {
    expect(plain(answerTokens("만 20세 - 39세 대상, R&D-일반 트랙", new Set()))).toBe("만 20세 - 39세 대상, R&D-일반 트랙");
  });

  it("줄머리 제목 기호(#)는 뺀다", () => {
    expect(plain(answerTokens("## 요약\n내용", new Set()))).toBe("요약\n내용");
  });
});
