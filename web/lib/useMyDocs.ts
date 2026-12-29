"use client";
// 내 보관함에 있는 서류 종류와 올린 날. 서류를 올리거나 지우면, 그리고 다른 창에서 돌아오면 바로 다시 읽는다(2026-12-29 멘토링, 팀 검토 전)
import { useEffect, useState } from "react";

import { DOCS_EVENT, latestByType, listDocs } from "@/lib/documents";

/** 종류 → 가장 최근에 올린 날. 로그인하지 않았거나 읽지 못하면 null */
export function useMyDocs(uid: string | null, on = true): Map<string, string | null> | null {
  const [have, setHave] = useState<Map<string, string | null> | null>(null);
  useEffect(() => {
    if (!uid || !on) return setHave(null);
    let alive = true;
    let last = 0;
    const load = () => {
      const mine = ++last; // 늦게 온 옛 응답이 새 목록을 덮지 않게
      void listDocs(uid).then((docs) => alive && mine === last && docs && setHave(latestByType(docs))); // 다시 읽기에 실패하면 지난 목록을 그대로 둔다
    };
    const back = () => document.visibilityState === "visible" && load();
    load();
    window.addEventListener(DOCS_EVENT, load);
    document.addEventListener("visibilitychange", back);
    return () => {
      alive = false;
      window.removeEventListener(DOCS_EVENT, load);
      document.removeEventListener("visibilitychange", back);
    };
  }, [uid, on]);
  return have;
}
