// 예전 마이페이지 '관심 공고' 주소. 관심 공고(/saved)로 합쳤다(2026-12-16)
import { redirect } from "next/navigation";

export default function MySavedRedirect() {
  redirect("/saved");
}
