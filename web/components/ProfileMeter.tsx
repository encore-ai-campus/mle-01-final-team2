"use client";
// 판정 준비표: 넣은 조건마다 '각' 도장을 찍어 보여 준다. 무엇을 더 넣으면 좋을지 한눈에 보이게 하는 것이 목적이다.
import { useEffect, useState } from "react";

import { useAuth } from "@/lib/auth";
import type { ProfileForm } from "@/lib/profile";
import { meterLine, profileChecks } from "@/lib/profileMeter";
import { loadRegions, regionName, type Region } from "@/lib/regions";

export default function ProfileMeter({ form, children }: { form: ProfileForm; children?: React.ReactNode }) {
  const { ready, session } = useAuth();
  const [regions, setRegions] = useState<Region[]>([]);
  const token = session?.access_token ?? "";
  useEffect(() => {
    if (!ready) return;
    let alive = true;
    loadRegions(token).then((d) => alive && setRegions(d.items));
    return () => {
      alive = false;
    };
  }, [ready, token]);

  const items = profileChecks(form, form.region ? regionName(regions, form.region) : null);
  const done = items.filter((x) => x.value).length;
  return (
    <aside className="meter" aria-label="판정 준비표">
      <div className="meter-head">
        <strong>판정 준비표</strong>
        <span className="meter-count" aria-label={`조건 ${items.length}개 중 ${done}개 입력`}>
          {done}
          <span>/{items.length}</span>
        </span>
      </div>
      <p className="meter-line" aria-live="polite">
        {meterLine(done, items.length)}
      </p>
      <ul className="meter-list">
        {items.map((x) => (
          <li key={x.key} className={x.value ? "on" : ""}>
            <span className="meter-stamp" aria-hidden="true">
              {x.value ? "각" : ""}
            </span>
            <span className="meter-label">{x.label}</span>
            <span className="meter-value">{x.value ?? <span className="sr-only">모름</span>}</span>
          </li>
        ))}
      </ul>
      {children}
    </aside>
  );
}
