// 메일로 접수하는 공고(2026-12-27). 포털의 '신청 방법' 칸 첫 줄에 메일 접수가 적혀 있을 때만 받는 주소를 읽는다.
// 문의처 메일은 접수처가 아닐 수 있어 쓰지 않는다. 보내기는 사용자가 자기 메일 프로그램에서 한다(자동 발송 없음).
type Section = { section: string; text: string };
type Notice = { title: string; organization?: string | null; is_open?: boolean; sections?: Section[] | null };
export type MailSubmit = { addresses: string[]; method: string; rules: string[]; alsoOnline: boolean };

const EMAIL = /[A-Za-z0-9][\w.+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+/g;
const MAIL = /메일|e-?mail/i;

/** 모집 중이고 메일 접수라고 적힌 공고면 받는 주소와 신청 방법 원문. 아니면 null */
export function mailSubmit(n: Notice): MailSubmit | null {
  if (n.is_open === false) return null;
  const method = (n.sections ?? [])
    .filter((s) => s.section === "apply_method")
    .map((s) => s.text.trim())
    .join("\n");
  const lines = method.split("\n");
  if (!MAIL.test(lines[0] ?? "")) return null; // '우편 접수 … ※ 이메일로 사본'처럼 메일만으로 끝나지 않는 공고는 뺀다
  const addresses = [...new Set(method.match(EMAIL) ?? [])];
  if (!addresses.length) return null;
  // 제목·파일 이름 규칙이 적힌 줄은 따로 보여 준다
  const rules = lines.filter((l) => /제목|파일\s*명|파일\s*이름/.test(l)).map((l) => l.replace(/^[\s※\-·*]+/, "").trim());
  return { addresses, method, rules, alsoOnline: /온라인/.test(lines[0]) };
}

export function mailDraft(n: Notice): { subject: string; body: string } {
  const title = n.title.trim();
  return {
    subject: `[신청] ${title} - (기업명)`,
    body: [
      `${n.organization ? `${n.organization} ` : ""}담당자님, 안녕하세요.`,
      "",
      `「${title}」 공고에 신청합니다.`,
      "",
      "- 기업명: ",
      "- 담당자: ",
      "- 연락처: ",
      "- 붙임: ",
      "",
      "확인 부탁드립니다. 감사합니다.",
    ].join("\n"),
  };
}

/** 메일 프로그램을 여는 주소. 줄바꿈은 CRLF로 넣는다(RFC 6068) */
export function mailtoHref(to: string, subject: string, body: string): string {
  return `mailto:${encodeURIComponent(to).replace(/%40/g, "@")}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body.replace(/\r?\n/g, "\r\n"))}`;
}
