"use client";
// 같은 업종·지역 기업이 볼 만한 모집 중 공고(2026-12-27). 분야별 개수와 마감 임박 공고만 센다. 다른 기업의 신청·선정 실적이 아니다.
import Link from "next/link";
import { useEffect, useState } from "react";

import { apiFetch, useAuth } from "@/lib/auth";
import { caughtMessage, errorMessage } from "@/lib/labels";
import { DdayBadge } from "./NoticeBits";

type Item = { notice_id: string; title: string; organization?: string | null; deadline?: string | null; d_day?: number | null };
type Board = {
  region_label: string | null;
  industries: { key: string; label: string }[];
  total: number;
  industry_total: number | null;
  soon_total: number;
  soon_days: number;
  soon: Item[];
  categories: { name: string; total: number; industry_total: number | null }[];
};
const TOP = 6;

export default function PeerNotices({ region }: { region: string }) {
  const { ready, session } = useAuth();
  const [industry, setIndustry] = useState("");
  const [data, setData] = useState<Board | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!ready || !session) return;
    let alive = true;
    setError("");
    const qs = new URLSearchParams({ ...(region ? { region } : {}), ...(industry ? { industry } : {}) });
    apiFetch(`/api/notices/peers?${qs}`)
      .then(async (r) => {
        const d = await r.json().catch(() => null);
        if (!alive) return;
        if (r.ok) setData(d as Board);
        else setError(errorMessage(d, r.status));
      })
      .catch((e) => alive && setError(caughtMessage(e)));
    return () => {
      alive = false;
    };
  }, [ready, session, region, industry]);

  if (!session) return null;
  const label = data?.industries.find((x) => x.key === industry)?.label;
  const cats = (data?.categories ?? []).filter((c) => !industry || c.industry_total).slice(0, TOP);
  return (
    <section className="panel">
      <h2>같은 업종·지역 기업이 볼 만한 공고</h2>
      <div className="muted">지금 모집 중인 공고를 센 것입니다. 다른 기업의 신청이나 선정 실적이 아닙니다.</div>
      {error && <div className="error">{error}</div>}
      {data && (
        <>
          <div className="row">
            <label>
              업종
              <select value={industry} onChange={(e) => setIndustry(e.target.value)}>
                <option value="">고르지 않음</option>
                {data.industries.map((x) => (
                  <option key={x.key} value={x.key}>
                    {x.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <p>
            {data.region_label ? `${data.region_label} 기업이 볼 수 있는 공고(전국 공고 포함)는` : "전체 지역의 공고는"} <b>{data.total.toLocaleString()}건</b>
            {label && (
              <>
                , 그중 제목이나 대상에 {label} 관련 말이 적힌 공고는 <b>{(data.industry_total ?? 0).toLocaleString()}건</b>
              </>
            )}
            입니다.
            {!region && <span className="muted"> 위에서 소재지를 고르면 지역에 맞춰 셉니다.</span>}
          </p>
          {cats.length > 0 && (
            <div className="table-wrap">
              <table className="compare">
                <thead>
                  <tr>
                    <th>분야</th>
                    {industry && <th>{label}</th>}
                    <th>전체</th>
                  </tr>
                </thead>
                <tbody>
                  {cats.map((c) => (
                    <tr key={c.name}>
                      <td>{c.name}</td>
                      {industry && <td>{c.industry_total}건</td>}
                      <td>{c.total}건</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <h3>
            {data.soon_days}일 안에 마감 <span className="muted">{data.soon_total}건</span>
          </h3>
          {data.soon.length === 0 && <div className="muted">해당하는 공고가 없습니다.</div>}
          <ul>
            {data.soon.map((n) => (
              <li key={n.notice_id}>
                <Link href={`/notices/${encodeURIComponent(n.notice_id)}`}>{n.title}</Link> <span className="muted">{n.organization}</span>{" "}
                <DdayBadge deadline={n.deadline} dDay={n.d_day} />
              </li>
            ))}
          </ul>
          <div className="muted">
            업종은 공고 제목과 대상에 적힌 말로만 셉니다. 적혀 있지 않은 공고도 신청할 수 있거나, 본문에서 업종을 제한할 수 있으니 원문을 확인하세요.
          </div>
        </>
      )}
    </section>
  );
}
