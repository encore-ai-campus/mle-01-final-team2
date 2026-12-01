"use client";
// 사업장 소재지 선택. 목록은 GET /api/concepts?scheme=region(그래프가 없으면 내장 지역 사전).
// 이 API는 로그인이 필요하다(API 명세). 로그인 전이면 안내를 띄우고, 로그인하면 다시 불러온다.
import Link from "next/link";
import { useEffect, useState } from "react";
import { apiFetch, useAuth } from "@/lib/auth";

type Region = { id: string; name: string; full_name: string | null; level: string | null };

export default function RegionSelect({ value, onChange }: { value: string; onChange: (e: React.ChangeEvent<HTMLSelectElement>) => void }) {
  const { ready, session } = useAuth();
  const [regions, setRegions] = useState<Region[]>([]);
  const [source, setSource] = useState("");
  const token = session?.access_token ?? "";

  useEffect(() => {
    if (!ready) return;
    let alive = true;
    apiFetch("/api/concepts?scheme=region")
      .then(async (r) => {
        if (r.status === 401) return { login: true };
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      })
      .then((d) => {
        if (!alive) return;
        if (d.login) {
          setRegions([]);
          setSource("login");
          return;
        }
        setRegions((d.items ?? []).filter((r: Region) => r.level !== "GROUP"));
        setSource(d.source ?? "");
      })
      .catch(() => alive && setSource("unavailable"));
    return () => {
      alive = false;
    };
  }, [ready, token]);

  const note =
    source === "neo4j" ? "그래프" : source === "local" ? "내장 사전" : source === "login" ? null : source ? "불러오기 실패" : null;

  return (
    <label>
      사업장 소재지 {note && <span>({note})</span>}
      {source === "login" && (
        <span className="muted">
          {" "}
          — 지역 목록은 <Link href="/login">로그인</Link> 후에 나옵니다
        </span>
      )}
      <select value={value} onChange={onChange}>
        <option value="">모름</option>
        {regions.map((r) => (
          <option key={r.id} value={r.id}>
            {r.full_name ?? r.name}
          </option>
        ))}
      </select>
    </label>
  );
}
