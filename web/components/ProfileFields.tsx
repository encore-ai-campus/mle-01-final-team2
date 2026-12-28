"use client";
// 내 기업 조건 입력칸(SCR-01-02). 공고 찾기와 공고 상세가 같이 쓴다. 비워 둔 칸은 '모름'이고 '제한 없음'으로 보지 않는다.
// 2026-12-15 화면 정비: 판정을 많이 가르는 질문(소재지·창업 단계·업력·대표 나이·신청 대상)만 먼저 보이고,
// 나머지(중소기업·규모·기업 형태·인증)는 '더 정확하게'로 접는다. 예/아니오는 누르는 단추로, 날짜 칸은 '날짜로 넣기'를 눌렀을 때만.
// 입력값·처리(toApiProfile)는 그대로다.
import { useId, useState } from "react";

import RegionSelect from "@/components/RegionSelect";
import { APPLICANT_TYPES, BUSINESS_TYPES, CERTIFICATIONS, INDIVIDUAL_TYPES, INDUSTRY_SECTORS, NONE, type ProfileForm, SORT_PREFS } from "@/lib/profile";

type Opt = { v: string; t: string };

/** 하나만 고르는 단추 묶음(라디오). 다시 누르면 '모름'으로 돌아간다 */
function Segmented({ name, label, value, options, onPick }: { name: string; label: string; value: string; options: Opt[]; onPick: (v: string) => void }) {
  return (
    <div className="seg" role="radiogroup" aria-label={label}>
      {options.map((o) => (
        <label key={o.v} className={`seg-opt${value === o.v ? " on" : ""}`}>
          <input
            type="radio"
            name={name}
            value={o.v}
            checked={value === o.v}
            onChange={() => onPick(o.v)}
            onClick={() => value === o.v && o.v !== "" && onPick("")}
          />
          {o.t}
        </label>
      ))}
    </div>
  );
}

// 질문 앞 작은 아이콘(2026-12-17 디자인 피드백 '설문지 같다'). 선 아이콘을 직접 그린다(외부 라이브러리 없음). 꾸밈이라 화면 읽기에서는 숨긴다
const ICONS: Record<string, React.ReactNode> = {
  region: (
    <>
      <path d="M12 21s-6-5.3-6-10.5a6 6 0 0 1 12 0C18 15.7 12 21 12 21z" />
      <circle cx="12" cy="10.5" r="2.2" />
    </>
  ),
  stage: (
    <>
      <path d="M12 20v-7" />
      <path d="M12 13c0-3.5 2.5-6 6-6 0 3.5-2.5 6-6 6z" />
      <path d="M12 15c0-2.8-2-4.8-5-4.8 0 2.8 2 4.8 5 4.8z" />
    </>
  ),
  calendar: (
    <>
      <rect x="4" y="5.5" width="16" height="14" rx="2.5" />
      <path d="M4 10h16M8.5 3.5v4M15.5 3.5v4" />
    </>
  ),
  person: (
    <>
      <circle cx="12" cy="8.5" r="3.5" />
      <path d="M5 20c.8-3.6 3.6-5.5 7-5.5s6.2 1.9 7 5.5" />
    </>
  ),
  building: (
    <>
      <path d="M5 20V6.5L12 4v16M12 9h7v11" />
      <path d="M3.5 20h17M8 9v.01M8 12.5v.01M8 16v.01M15.5 12.5v.01M15.5 16v.01" />
    </>
  ),
  shield: (
    <>
      <path d="M12 3.5 5 6v5.5c0 4.3 3 7.6 7 9 4-1.4 7-4.7 7-9V6l-7-2.5z" />
      <path d="m9 12 2 2 4-4" />
    </>
  ),
  chart: <path d="M5 20V12M10 20V8M15 20v-5M20 20V5" />,
  trade: (
    <>
      <path d="M4 20V10l5 3v-3l5 3V6h6v14z" />
      <path d="M3 20h18M8 16.5v.01M12 16.5v.01M16.5 16.5v.01" />
    </>
  ),
  sort: <path d="M7 5v14M4 16l3 3 3-3M17 19V5M14 8l3-3 3 3" />,
};

function QTitle({ icon, children }: { icon: keyof typeof ICONS; children: React.ReactNode }) {
  return (
    <span className="q-title">
      <span className="q-ico" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          {ICONS[icon]}
        </svg>
      </span>
      {children}
    </span>
  );
}

export default function ProfileFields({ form, onChange, compact = false }: { form: ProfileForm; onChange: (f: ProfileForm) => void; compact?: boolean }) {
  const uid = useId();
  const cid = (group: string, i: number) => `${uid}-${group}-${i}`;
  const set = (k: keyof ProfileForm) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => onChange({ ...form, [k]: e.target.value });
  const put = (k: keyof ProfileForm, v: string) => onChange({ ...form, [k]: v });
  // 날짜로 넣은 값이 있으면 날짜 칸을 연다
  const [ageByDate, setAgeByDate] = useState(!!form.business_start_date && !form.business_age_years);
  const [founderByDate, setFounderByDate] = useState(!!form.birth_date && !form.founder_age);
  const toggle = (t: string, k: "applicant_type" | "industry_sectors" = "applicant_type") =>
    onChange({ ...form, [k]: form[k].includes(t) ? form[k].filter((x) => x !== t) : [...form[k], t] });
  // '해당 없음'은 다른 항목과 함께 고를 수 없다
  const pick = (k: "business_types" | "certifications", t: string) => {
    const cur = form[k];
    const next = cur.includes(t) ? cur.filter((x) => x !== t) : t === NONE ? [NONE] : [...cur.filter((x) => x !== NONE), t];
    onChange({ ...form, [k]: next });
  };
  const chip = (group: string, i: number, t: string, on: boolean, act: () => void, aria: string) => (
    <label className="check choice" key={t} htmlFor={cid(group, i)}>
      <input id={cid(group, i)} type="checkbox" aria-label={aria} checked={on} onChange={act} /> {t}
    </label>
  );
  const checks = (k: "business_types" | "certifications", items: string[], legend: string) => (
    <fieldset className="plain choice-set">
      <legend className="field-legend">{legend}</legend>
      <div className="choice-chips">{items.map((t, i) => chip(k, i, t, form[k].includes(t), () => pick(k, t), `${legend}: ${t}`))}</div>
    </fieldset>
  );
  const companyTypes = APPLICANT_TYPES.filter((t) => !INDIVIDUAL_TYPES.includes(t) && t !== "대학" && t !== "연구기관");
  const otherTypes = APPLICANT_TYPES.filter((t) => !companyTypes.includes(t));
  const extra =
    (form.sme_status ? 1 : 0) + (form.employees ? 1 : 0) + (form.revenue_million ? 1 : 0) + form.business_types.length + form.certifications.length;

  const switchLink = (on: boolean, flip: () => void, dateText: string) =>
    compact ? null : (
      <button type="button" className="field-switch" onClick={flip}>
        {on ? "숫자로 넣기" : dateText}
      </button>
    );

  return (
    <div className="profile-fields">
      <div className="q-list">
        <div className="q-row">
          <div className="q-label">
            <QTitle icon="region">어디에서 사업하나요</QTitle>
          </div>
          <div className="q-input">
            <RegionSelect value={form.region} onChange={set("region")} label="사업장 소재지" emptyLabel="시·도 선택" />
          </div>
        </div>

        <div className="q-row">
          <div className="q-label">
            <QTitle icon="stage">창업 단계</QTitle>
          </div>
          <div className="q-input">
            <Segmented
              name={cid("stage", 0)}
              label="예비창업자"
              value={form.pre_founder}
              onPick={(v) => put("pre_founder", v)}
              options={[
                { v: "yes", t: "창업 전(예비창업자)" },
                { v: "no", t: "창업 후" },
                { v: "", t: "모름" },
              ]}
            />
          </div>
        </div>

        <div className="q-row">
          <div className="q-label">
            <QTitle icon="calendar">업력</QTitle>
            {switchLink(ageByDate, () => setAgeByDate(!ageByDate), "개시일로 넣기")}
          </div>
          <div className="q-input">
            {ageByDate && !compact ? (
              <input type="date" className="q-date" aria-label="사업 개시일" value={form.business_start_date} onChange={set("business_start_date")} />
            ) : (
              <span className="input-unit q-num">
                <input type="number" aria-label="업력(년)" min={0} step="0.5" value={form.business_age_years} onChange={set("business_age_years")} placeholder="예: 2" />
                <span aria-hidden="true">년</span>
              </span>
            )}
            <span className="q-hint">{form.pre_founder === "yes" ? "창업 전이면 비워 두세요" : "사업자 등록일부터 센 햇수"}</span>
          </div>
        </div>

        <div className="q-row">
          <div className="q-label">
            <QTitle icon="person">대표 나이</QTitle>
            {switchLink(founderByDate, () => setFounderByDate(!founderByDate), "생년월일로 넣기")}
          </div>
          <div className="q-input">
            {founderByDate && !compact ? (
              <input type="date" className="q-date" aria-label="대표자 생년월일" value={form.birth_date} onChange={set("birth_date")} />
            ) : (
              <span className="input-unit q-num">
                <input type="number" aria-label="대표자 만 나이" min={0} max={120} value={form.founder_age} onChange={set("founder_age")} placeholder="예: 34" />
                <span aria-hidden="true">세</span>
              </span>
            )}
            <span className="q-hint">만 나이 · 청년 창업 공고를 가릅니다</span>
          </div>
        </div>

        <fieldset className="plain q-row">
          <legend className="q-label">
            <QTitle icon="building">신청 대상</QTitle>
          </legend>
          <div className="q-input">
            <div className="choice-chips">
              {companyTypes.map((t, i) => chip("applicant", i, t, form.applicant_type.includes(t), () => toggle(t), `신청 대상: ${t}`))}
              <span className="chip-sep" aria-hidden="true" />
              {otherTypes.map((t, i) => chip("applicant-o", i, t, form.applicant_type.includes(t), () => toggle(t), `신청 대상: ${t}`))}
            </div>
            <span className="q-hint">회사라면 &lsquo;일반기업&rsquo; · 여러 개 고르면 하나라도 맞을 때 충족</span>
          </div>
        </fieldset>

        <fieldset className="plain q-row">
          <legend className="q-label">
            <QTitle icon="trade">업종</QTitle>
          </legend>
          <div className="q-input">
            <div className="choice-chips">
              {INDUSTRY_SECTORS.map((t, i) => chip("industry", i, t, form.industry_sectors.includes(t), () => toggle(t, "industry_sectors"), `업종: ${t}`))}
            </div>
            <span className="q-hint">맞는 것을 모두 고르세요(식품을 만들면 제조업과 농림수산·식품) · 목록에 없으면 비워 두세요</span>
          </div>
        </fieldset>
      </div>

      <details className="more-fields q-more" open={extra > 0 || undefined}>
        <summary>
          <span>더 정확하게 판정하기</span>
          <span className="muted">중소기업 여부 · 규모 · 기업 형태 · 인증{extra ? ` · ${extra}개 입력` : ""}</span>
        </summary>
        <div className="q-list">
          <div className="q-row">
            <div className="q-label">
              <QTitle icon="shield">중소기업 여부</QTitle>
            </div>
            <div className="q-input">
              <Segmented
                name={cid("sme", 0)}
                label="중소기업 여부"
                value={form.sme_status}
                onPick={(v) => put("sme_status", v)}
                options={[
                  { v: "certified", t: "확인서 있음" },
                  { v: "expected", t: "예정(확인서 없음)" },
                  { v: "", t: "모름" },
                ]}
              />
              {form.sme_status === "certified" && (
                <label className="q-sub" title="중소기업 기준은 해마다 바뀌어 확인서에 유효기간이 있습니다. 보통 다음 해 3월 31일까지입니다.">
                  확인서 유효기간(끝나는 날)
                  <input type="date" aria-label="중소기업확인서 유효기간(끝나는 날)" value={form.sme_cert_valid_until} onChange={set("sme_cert_valid_until")} />
                  <span className="q-hint">비우면 유효한 것으로 봅니다. 마감 전에 끝나면 새 확인서가 필요하다고 알려 드립니다.</span>
                </label>
              )}
            </div>
          </div>
          <div className="q-row">
            <div className="q-label">
              <QTitle icon="chart">규모</QTitle>
            </div>
            <div className="q-input q-pair">
              <span className="input-unit q-num">
                <input type="number" aria-label="상시 근로자 수(명)" min={0} step="1" value={form.employees} onChange={set("employees")} placeholder="근로자 예: 5" />
                <span aria-hidden="true">명</span>
              </span>
              <span className="input-unit q-num">
                <input type="number" aria-label="최근 매출액(백만원)" min={0} step="1" value={form.revenue_million} onChange={set("revenue_million")} placeholder="매출 예: 300" />
                <span aria-hidden="true">백만원</span>
              </span>
            </div>
          </div>
          <div className="q-row q-row-wide">
            {checks("business_types", BUSINESS_TYPES, "기업 형태")}
            {checks("certifications", CERTIFICATIONS, "보유 인증·확인")}
            <span className="q-hint">안 고르면 모름 · 하나도 없으면 &lsquo;해당 없음&rsquo;</span>
          </div>
          <div className="q-row">
            <div className="q-label">
              <QTitle icon="sort">보는 순서</QTitle>
            </div>
            <div className="q-input">
              <select aria-label="결과·알림 정렬 선호" value={form.sort_pref ?? ""} onChange={set("sort_pref")}>
                {SORT_PREFS.map((o) => (
                  <option key={o.key} value={o.key}>
                    {o.label}
                  </option>
                ))}
              </select>
              <span className="q-hint">공고찾기 결과와 새 공고 알림 메일을 이 순서로 보여 드립니다. 판정에는 쓰지 않습니다.</span>
            </div>
          </div>
        </div>
      </details>
    </div>
  );
}
