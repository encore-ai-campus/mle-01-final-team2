"use client";
// 내 기업 조건 입력칸(SCR-01-02). 공고 찾기와 공고 상세가 같이 쓴다. 비워 둔 칸은 '모름'이고 '제한 없음'으로 보지 않는다.
// 2026-12-15 화면 정비: 판정을 많이 가르는 질문(소재지·창업 단계·업력·대표 나이·신청 대상)만 먼저 보이고,
// 나머지(중소기업·규모·기업 형태·인증)는 '더 정확하게'로 접는다. 예/아니오는 누르는 단추로, 날짜 칸은 '날짜로 넣기'를 눌렀을 때만.
// 입력값·처리(toApiProfile)는 그대로다.
import { useId, useState } from "react";

import RegionSelect from "@/components/RegionSelect";
import { APPLICANT_TYPES, BUSINESS_TYPES, CERTIFICATIONS, INDIVIDUAL_TYPES, NONE, type ProfileForm, SORT_PREFS } from "@/lib/profile";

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

export default function ProfileFields({ form, onChange, compact = false }: { form: ProfileForm; onChange: (f: ProfileForm) => void; compact?: boolean }) {
  const uid = useId();
  const cid = (group: string, i: number) => `${uid}-${group}-${i}`;
  const set = (k: keyof ProfileForm) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => onChange({ ...form, [k]: e.target.value });
  const put = (k: keyof ProfileForm, v: string) => onChange({ ...form, [k]: v });
  // 날짜로 넣은 값이 있으면 날짜 칸을 연다
  const [ageByDate, setAgeByDate] = useState(!!form.business_start_date && !form.business_age_years);
  const [founderByDate, setFounderByDate] = useState(!!form.birth_date && !form.founder_age);
  const toggle = (t: string) =>
    onChange({ ...form, applicant_type: form.applicant_type.includes(t) ? form.applicant_type.filter((x) => x !== t) : [...form.applicant_type, t] });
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
          <div className="q-label">어디에서 사업하나요</div>
          <div className="q-input">
            <RegionSelect value={form.region} onChange={set("region")} label="사업장 소재지" emptyLabel="시·도 선택" />
          </div>
        </div>

        <div className="q-row">
          <div className="q-label">창업 단계</div>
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
            업력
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
            대표 나이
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
          <legend className="q-label">신청 대상</legend>
          <div className="q-input">
            <div className="choice-chips">
              {companyTypes.map((t, i) => chip("applicant", i, t, form.applicant_type.includes(t), () => toggle(t), `신청 대상: ${t}`))}
              <span className="chip-sep" aria-hidden="true" />
              {otherTypes.map((t, i) => chip("applicant-o", i, t, form.applicant_type.includes(t), () => toggle(t), `신청 대상: ${t}`))}
            </div>
            <span className="q-hint">회사라면 &lsquo;일반기업&rsquo; · 여러 개 고르면 하나라도 맞을 때 충족</span>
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
            <div className="q-label">중소기업 여부</div>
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
            <div className="q-label">규모</div>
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
            <div className="q-label">보는 순서</div>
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
