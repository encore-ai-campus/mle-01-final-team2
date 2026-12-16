"use client";
// 마이페이지 첫 화면: 내 기업 조건. 예전 한 페이지 주소(/my#my-saved 등)로 오면 나뉜 화면으로 옮긴다
import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { legacyMyHref } from "@/components/MyNav";
import MyProfile from "@/components/MyProfile";

export default function MyProfilePage() {
  const router = useRouter();
  useEffect(() => {
    const to = legacyMyHref(window.location.hash);
    if (to && to !== "/my") router.replace(to);
  }, [router]);
  return (
    <>
      <h2>내 기업 조건</h2>
      <MyProfile />
    </>
  );
}
