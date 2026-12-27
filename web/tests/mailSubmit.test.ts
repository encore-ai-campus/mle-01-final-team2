import { describe, expect, it } from "vitest";

import { mailDraft, mailSubmit, mailtoHref } from "@/lib/mailSubmit";

const n = (text: string, section = "apply_method", is_open = true) => ({ title: "수출 지원 & 모집", organization: "가나진흥원", is_open, sections: [{ section, text }] });

describe("mailSubmit", () => {
  it("신청 방법 첫 줄이 메일 접수일 때만 주소를 읽는다", () => {
    expect(mailSubmit(n("이메일 접수 (apply@example.com)"))?.addresses).toEqual(["apply@example.com"]);
    expect(mailSubmit(n("방문 또는 이메일 접수\n- 이메일 : apply@example.com"))?.addresses).toEqual(["apply@example.com"]);
    expect(mailSubmit(n("우편 접수\n※ 사본은 이메일(apply@example.com)로 제출"))).toBeNull();
    expect(mailSubmit(n("온라인 접수\n※ 문의 apply@example.com"))).toBeNull();
    expect(mailSubmit(n("이메일 접수\n※ 공고문 참조"))).toBeNull(); // 주소가 없다
  });
  it("문의처·마감 공고는 쓰지 않는다", () => {
    expect(mailSubmit(n("이메일 문의 ask@example.com", "contact"))).toBeNull();
    expect(mailSubmit(n("이메일 접수 (apply@example.com)", "apply_method", false))).toBeNull();
  });
  it("주소가 여럿이면 모두 주고, 제목 규칙과 온라인 병행을 알린다", () => {
    const m = mailSubmit(n("온라인 및 이메일 접수(a@example.com, b@example.com, a@example.com)\n※ 메일 제목 앞에 [시험평가] 기재"));
    expect(m).toMatchObject({ addresses: ["a@example.com", "b@example.com"], rules: ["메일 제목 앞에 [시험평가] 기재"], alsoOnline: true });
  });
});

describe("mailtoHref", () => {
  it("제목·본문의 &와 줄바꿈이 다른 칸으로 새지 않는다", () => {
    const d = mailDraft(n(""));
    const u = new URL(mailtoHref("a@example.com", d.subject, d.body));
    expect(u.pathname).toBe("a@example.com");
    expect([...u.searchParams.keys()]).toEqual(["subject", "body"]);
    expect(u.searchParams.get("subject")).toBe(d.subject);
    expect(u.searchParams.get("body")).toBe(d.body.replace(/\n/g, "\r\n"));
    expect(mailtoHref("a?cc=x@example.com", "", "")).not.toContain("?cc");
  });
});
