// 서류 보관함 형식 확인(lib/fileMagic) 시험: 확장자와 파일 앞부분(매직 바이트)이 맞아야 받는다.
import { describe, expect, it } from "vitest";

import { MAX_DOC_BYTES, matchesExtension, sniffKind } from "@/lib/fileMagic";

const bytes = (...xs: (number | string)[]) =>
  new Uint8Array(xs.flatMap((x) => (typeof x === "string" ? [...x].map((c) => c.charCodeAt(0)) : [x])));

const PDF = bytes("%PDF-1.7\n");
const PNG = bytes(0x89, "PNG", 0x0d, 0x0a, 0x1a, 0x0a, 0, 0);
const JPEG = bytes(0xff, 0xd8, 0xff, 0xe0, 0, 0x10, "JFIF");
const ZIP = bytes("PK", 3, 4, 20, 0);
const OLE = bytes(0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1);
const EXE = bytes("MZ", 0x90, 0);

describe("matchesExtension", () => {
  it("맞는 형식은 받는다", () => {
    expect(matchesExtension("pdf", PDF)).toBe(true);
    expect(matchesExtension("png", PNG)).toBe(true);
    expect(matchesExtension("jpg", JPEG)).toBe(true);
    expect(matchesExtension("JPEG", JPEG)).toBe(true);
    expect(matchesExtension("docx", ZIP)).toBe(true);
    expect(matchesExtension("hwpx", ZIP)).toBe(true);
    expect(matchesExtension("hwp", OLE)).toBe(true);
  });

  it("확장자만 바꾼 파일은 막는다", () => {
    expect(matchesExtension("pdf", EXE)).toBe(false);
    expect(matchesExtension("pdf", PNG)).toBe(false);
    expect(matchesExtension("png", JPEG)).toBe(false);
    expect(matchesExtension("docx", PDF)).toBe(false);
    expect(matchesExtension("hwp", ZIP)).toBe(false);
    expect(matchesExtension("hwpx", OLE)).toBe(false);
  });

  it("빈 파일·짧은 파일·받지 않는 확장자는 막는다", () => {
    expect(matchesExtension("pdf", new Uint8Array())).toBe(false);
    expect(matchesExtension("png", bytes(0x89, "PN"))).toBe(false);
    expect(matchesExtension("exe", EXE)).toBe(false);
    expect(matchesExtension("txt", PDF)).toBe(false);
  });

  it("PDF는 앞 1KB 안에서 %PDF-를 찾는다", () => {
    expect(sniffKind(new Uint8Array([...bytes(0xef, 0xbb, 0xbf), ...PDF]))).toBe("pdf");
    const late = new Uint8Array(1100);
    late.set(PDF, 1050);
    expect(sniffKind(late)).toBe(null);
  });
});

it("크기 상한은 버킷(10485760 바이트)과 같다", () => {
  expect(MAX_DOC_BYTES).toBe(10485760);
});
