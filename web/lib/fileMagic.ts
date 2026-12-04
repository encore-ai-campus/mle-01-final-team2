// 서류 보관함에 올리기 전 파일 앞부분(매직 바이트)으로 실제 형식을 확인한다(보안 점검 후속, 2026-12-04).
// 확장자만 바꾼 파일(예: .exe를 .pdf로)이 Storage에 PDF 형식으로 들어가지 않게 한다. 화면 확인이라 우회는 막지 못하고,
// 크기·형식 상한은 버킷(supabase/migrations/20261203200000_user_documents.sql)이 다시 막는다.
// DOCX·HWPX는 둘 다 ZIP이라 앞부분만으로는 서로 구분하지 않는다.

/** 버킷 file_size_limit(10485760)과 같은 값. 바꾸면 마이그레이션도 같이 바꾼다 */
export const MAX_DOC_BYTES = 10 * 1024 * 1024;

/** 형식 확인에 읽을 앞부분 길이(PDF는 앞 1KB 안에 %PDF- 가 있으면 받는다) */
export const SNIFF_BYTES = 1024;

const PDF = [0x25, 0x50, 0x44, 0x46, 0x2d]; // %PDF-
const PNG = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
const JPEG = [0xff, 0xd8, 0xff];
const ZIP = [0x50, 0x4b, 0x03, 0x04]; // PK\x03\x04 (DOCX·HWPX)
const OLE = [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]; // HWP 5.0(OLE 복합 문서)

function startsAt(head: Uint8Array, sig: number[], at = 0): boolean {
  if (head.length < at + sig.length) return false;
  return sig.every((b, i) => head[at + i] === b);
}

/** 앞부분으로 본 형식. 모르면 null */
export function sniffKind(head: Uint8Array): "pdf" | "png" | "jpeg" | "zip" | "ole" | null {
  if (startsAt(head, PNG)) return "png";
  if (startsAt(head, JPEG)) return "jpeg";
  if (startsAt(head, ZIP)) return "zip";
  if (startsAt(head, OLE)) return "ole";
  const end = Math.min(head.length, SNIFF_BYTES) - PDF.length;
  for (let i = 0; i <= end; i++) if (startsAt(head, PDF, i)) return "pdf";
  return null;
}

const EXPECT: Record<string, ReturnType<typeof sniffKind>> = {
  pdf: "pdf",
  png: "png",
  jpg: "jpeg",
  jpeg: "jpeg",
  docx: "zip",
  hwpx: "zip",
  hwp: "ole",
};

/** 확장자(소문자, 점 없이)와 파일 앞부분이 맞는지. 받지 않는 확장자면 false */
export function matchesExtension(ext: string, head: Uint8Array): boolean {
  const want = EXPECT[ext.toLowerCase()];
  return want != null && sniffKind(head) === want;
}
