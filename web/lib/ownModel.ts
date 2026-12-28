// '우리 모델만 쓰기'(2026-12-28): 켜면 질문과 신청서 내용을 OpenAI로 보내지 않는다. 챗봇·공고 상세·신청서 작성이 같은 값을 쓴다.
// 선택은 이 브라우저에만 둔다(계정에 저장하지 않는다). 저장이 막힌 브라우저에서는 이 탭에서만 기억한다.
const KEY = "jiwongak.ownModelOnly.v1";
export const OWN_MODEL_EVENT = "jiwongak:own-model";
let memory = false;

export function ownModelOnly(): boolean {
  try {
    const v = window.localStorage.getItem(KEY);
    return v === null ? memory : v === "1";
  } catch {
    return memory;
  }
}

export function setOwnModelOnly(on: boolean): void {
  memory = on;
  try {
    window.localStorage.setItem(KEY, on ? "1" : "0");
  } catch {
    // 옛 값이 남으면 화면과 다르게 보내므로 지워 본다
    try {
      window.localStorage.removeItem(KEY);
    } catch {
      /* 저장소를 못 쓰면 memory만 쓴다 */
    }
  }
  if (typeof window !== "undefined") window.dispatchEvent(new Event(OWN_MODEL_EVENT));
}

export const OWN_MODEL_ON_NOTE = "'우리 모델만 쓰기'를 켜 두어 OpenAI로 다시 시도하지 않았습니다. 잠시 뒤 다시 시도하거나 스위치를 끄고 이용해 주세요.";
