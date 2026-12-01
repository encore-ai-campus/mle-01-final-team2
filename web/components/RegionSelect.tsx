"use client";
// 사업장 소재지 선택: 시도 → 시군구 두 단계. 값은 지역 개념 ID 하나다(시도만 고르면 시도 ID = '시도 전체').
// 목록은 GET /api/concepts?scheme=region(그래프가 없으면 내장 지역 사전). 이 API는 로그인이 필요하다(API 명세).
// 로그인 전이면 안내를 띄우고, 로그인하면 다시 불러온다. 바꿀 때마다 select의 change 이벤트를 그대로 넘긴다(부르는 쪽은 e.target.value만 본다).
import Link from "next/link";
import { useEffect, useId, useMemo, useState } from "react";

import { useAuth } from "@/lib/auth";
import { groupRegions, loadRegions, regionName, sidoOf, type Region } from "@/lib/regions";

type Props = {
  value: string;
  onChange: (e: React.ChangeEvent<HTMLSelectElement>) => void;
  label?: string;
  emptyLabel?: string;
};

export default function RegionSelect({ value, onChange, label = "사업장 소재지", emptyLabel = "모름" }: Props) {
  const { ready, session } = useAuth();
  const [regions, setRegions] = useState<Region[]>([]);
  const [source, setSource] = useState("");
  const token = session?.access_token ?? "";
  const uid = useId();

  useEffect(() => {
    if (!ready) return;
    let alive = true;
    loadRegions(token).then((d) => {
      if (!alive) return;
      setRegions(d.items);
      setSource(d.source);
    });
    return () => {
      alive = false;
    };
  }, [ready, token]);

  const groups = useMemo(() => groupRegions(regions), [regions]);
  const sido = value ? (sidoOf(value) ?? "") : "";
  const group = groups.find((g) => g.sido.id === sido);
  // 목록에 없는 값(묶음 지역·예전 값, 목록을 아직 못 받은 경우)도 지우지 않고 보여 준다
  const orphan = value && !group ? (regionName(regions, value) ?? "저장된 지역") : null;

  return (
    <div className="region-pick" role="group" aria-labelledby={`${uid}-l`}>
      <span id={`${uid}-l`} className="region-label">
        {label}
      </span>
      {source === "login" && (
        <span className="muted">
          지역 목록은 <Link href="/login">로그인</Link> 후에 나옵니다
        </span>
      )}
      {source === "unavailable" && <span className="muted">지역 목록을 불러오지 못했습니다</span>}
      <div className="region-selects">
        <select aria-label={`${label}: 시도`} value={orphan ? value : sido} onChange={onChange}>
          <option value="">{emptyLabel}</option>
          {orphan && <option value={value}>{orphan}</option>}
          {groups.map((g) => (
            <option key={g.sido.id} value={g.sido.id}>
              {g.sido.full_name ?? g.sido.name}
            </option>
          ))}
        </select>
        <select aria-label={`${label}: 시군구`} value={group ? value : ""} onChange={onChange} disabled={!group || group.children.length === 0}>
          {group ? (
            <>
              <option value={group.sido.id}>전체({group.sido.name})</option>
              {group.children.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label}
                </option>
              ))}
            </>
          ) : (
            <option value="">시도를 먼저 고르세요</option>
          )}
        </select>
      </div>
    </div>
  );
}
