"use client";
// 회사명으로 내 기업 조건 채우기(2026-12-27). 공개된 법인 정보를 후보로 보여 주고, 사용자가 확인한 값만 입력칸에 넣는다.
// 저장은 하지 않는다: 넣은 뒤에 아래의 저장 단추를 눌러야 저장된다. 서버에 키가 없으면(활용신청 전) 이 구역은 보이지 않는다.
import { useEffect, useState } from "react";

import { apiFetch, useAuth } from "@/lib/auth";
import { type Company, companyFields } from "@/lib/company";
import { caughtMessage, errorMessage } from "@/lib/labels";
import type { ProfileForm } from "@/lib/profile";

export default function CompanyLookup({ form, onApply }: { form: ProfileForm; onApply: (patch: Partial<ProfileForm>) => void }) {
  const { session } = useAuth();
  const [enabled, setEnabled] = useState(false);
  const [name, setName] = useState("");
  const [items, setItems] = useState<Company[] | null>(null);
  const [picked, setPicked] = useState<Company | null>(null);
  const [off, setOff] = useState<string[]>([]); // 사용자가 뺀 칸
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");

  useEffect(() => {
    if (!session) return setEnabled(false);
    let alive = true;
    apiFetch("/api/company-info")
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { enabled?: boolean } | null) => alive && setEnabled(d?.enabled === true))
      .catch(() => alive && setEnabled(false));
    return () => {
      alive = false;
    };
  }, [session]);
  if (!enabled) return null;

  const search = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setMsg("");
    setItems(null);
    setPicked(null);
    try {
      const r = await apiFetch("/api/company-info/search", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ name: name.trim() }) });
      const d = await r.json().catch(() => null);
      if (!r.ok) setMsg(errorMessage(d, r.status));
      else setItems((d as { items: Company[] }).items);
    } catch (err) {
      setMsg(caughtMessage(err));
    } finally {
      setBusy(false);
    }
  };
  const fields = picked ? companyFields(picked, form) : [];
  const apply = () => {
    onApply(Object.assign({}, ...fields.filter((f) => !off.includes(f.key)).map((f) => f.patch)));
    setItems(null);
    setPicked(null);
    setMsg("확인한 값을 입력칸에 넣었습니다. 아직 저장하지 않았으니, 살펴본 뒤 아래에서 저장하세요.");
  };

  return (
    <details className="company-lookup">
      <summary>회사명으로 채우기(법인만)</summary>
      <div className="muted">
        금융위원회가 공개한 기업 기본정보에서 찾습니다. 개인사업자와 예비창업자는 나오지 않습니다. 넣은 회사명은 저장하지 않습니다.
      </div>
      <form className="row" onSubmit={search}>
        <input type="text" aria-label="회사명" value={name} minLength={2} maxLength={50} required onChange={(e) => setName(e.target.value)} placeholder="법인 이름" />
        <button type="submit" disabled={busy || name.trim().length < 2}>
          {busy ? "찾는 중…" : "찾기"}
        </button>
      </form>
      {items && !picked && (
        <>
          {items.length === 0 && <div className="muted">찾은 회사가 없습니다. 조건을 직접 넣어 주세요.</div>}
          <ul className="company-list">
            {items.map((c, i) => (
              <li key={i}>
                <button
                  type="button"
                  onClick={() => {
                    setPicked(c);
                    setOff([]);
                  }}
                >
                  <b>{c.name}</b> <span className="muted">{[c.address, c.industry, c.established_on && `설립 ${c.established_on}`].filter(Boolean).join(" · ")}</span>
                </button>
              </li>
            ))}
          </ul>
          {items.length > 0 && <div className="muted">이름이 같은 다른 회사일 수 있습니다. 주소와 설립일을 보고 고르세요.</div>}
        </>
      )}
      {picked && (
        <>
          <div>
            <b>{picked.name}</b> <span className="muted">{picked.as_of ? `${picked.as_of} 공개 정보` : "공개 날짜 모름"}</span>
          </div>
          {fields.length === 0 && <div className="muted">조건에 넣을 수 있는 값이 없습니다.</div>}
          {fields.map((f) => (
            <label className="check" key={f.key}>
              <input type="checkbox" checked={!off.includes(f.key)} onChange={(e) => setOff(e.target.checked ? off.filter((k) => k !== f.key) : [...off, f.key])} />
              <span>
                {f.label}: <b>{f.value}</b>
                {f.note && <span className="muted"> {f.note}</span>}
              </span>
            </label>
          ))}
          <div className="muted">지금 값과 다를 수 있습니다. 맞는 것만 남기고 넣으세요. 이미 넣은 값은 바뀝니다.</div>
          <div className="row">
            <button type="button" className="primary" onClick={apply} disabled={fields.every((f) => off.includes(f.key))}>
              확인한 값 넣기
            </button>
            <button type="button" onClick={() => setPicked(null)}>
              다른 회사 고르기
            </button>
          </div>
        </>
      )}
      {msg && (
        <div className="muted" role="status">
          {msg}
        </div>
      )}
    </details>
  );
}
