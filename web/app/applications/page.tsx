// 예전 '내 신청' 주소. 관심 공고(/saved)로 합쳤다(2026-12-16)
import { redirect } from "next/navigation";

export default function ApplicationsRedirect() {
  redirect("/saved");
}
