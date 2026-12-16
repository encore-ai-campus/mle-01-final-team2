import { describe, expect, it } from "vitest";

import { arrivedFromLogin } from "@/lib/loginRedirect";

describe("arrivedFromLogin", () => {
  it("로그인 링크·Google에서 돌아온 주소면 참", () => {
    expect(arrivedFromLogin("#access_token=abc&token_type=bearer", "", false)).toBe(true);
    expect(arrivedFromLogin("", "?code=xyz", false)).toBe(true);
    expect(arrivedFromLogin("", "", true)).toBe(true);
  });
  it("그냥 연 로그인 화면(계정·로그아웃)이면 거짓", () => {
    expect(arrivedFromLogin("", "", false)).toBe(false);
    expect(arrivedFromLogin("#error=access_denied", "", false)).toBe(false);
    expect(arrivedFromLogin("#my_access_token=x", "?barcode=1", false)).toBe(false);
  });
});
