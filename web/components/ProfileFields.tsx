"use client";
// 내 기업 조건 입력칸(SCR-01-02). 공고 찾기와 공고 상세가 같이 쓴다. 비워 둔 칸은 '모름'이고 '제한 없음'으로 보지 않는다.
import { useId } from "react";

import RegionSelect from "@/components/RegionSelect";
import { APPLICANT_TYPES, BUSINESS_TYPES, CERTIFICATIONS, NONE, type ProfileForm } from "@/lib/profile";

export default function ProfileFields({ form, onChange, compact = false }: { form: ProfileForm; onChange: (f: ProfileForm) => void; compact?: boolean }) {
  // 체크박스마다 id와 label htmlFor를 짝지어 화면 읽기 프로그램이 항목 이름을 읽게 한다(같은 화면에 폼이 둘 있어도 id가 겹치지 않게 useId)
  const uid = useId();
  const cid = (group: string, i: number) => `${uid}-${group}-${i}`;
  const set = (k: keyof ProfileForm) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => onChange({ ...form, [k]: e.target.value });
  const toggle = (t: string) =>
    onChange({ ...form, applicant_type: form.applicant_type.includes(t) ? form.applicant_type.filter((x) => x !== t) : [...form.applicant_type, t] });
  // '해당 없음'은 다른 항목과 함께 고를 수 없다
  const pick = (k: "business_types" | "certifications", t: string) => {
    const cur = form[k];
    const next = cur.includes(t) ? cur.filter((x) => x !== t) : t === NONE ? [NONE] : [...cur.filter((x) => x !== NONE), t];
    onChange({ ...form, [k]: next });
  };
  const checks = (k: "business_types" | "certifications", items: string[], legend: string) => (
    <fieldset className="plain choice-set">
      <legend className="field-legend">{legend}</legend>
      <div className="choice-chips">
        {items.map((t, i) => (
          <label className="check choice" key={t} htmlFor={cid(k, i)}>
            <input id={cid(k, i)} type="checkbox" aria-label={`${legend.split("(")[0]}: ${t}`} checked={form[k].includes(t)} onChange={() => pick(k, t)} /> {t}
          </label>
        ))}
      </div>
    </fieldset>
  );
  const picked = form.business_types.length + form.certifications.length;
  // 화면 묶음(2026-12-08 화면 정비): 기본 정보 / 업력·대표자 / 규모 / 신청 대상. 입력칸·값·처리는 그대로다
  return (
    <div className="profile-fields">
      <section className="field-group" aria-label="기본 정보">
        <h3 className="field-group-title">기본 정보</h3>
        <div className="grid">
          <RegionSelect value={form.region} onChange={set("region")} />
          <label>
            예비창업자
            <select aria-label="예비창업자" value={form.pre_founder} onChange={set("pre_founder")}>
              <option value="">모름</option>
              <option value="yes">예</option>
              <option value="no">아니오</option>
            </select>
          </label>
          <label>
            중소기업 여부
            <select aria-label="중소기업 여부" value={form.sme_status} onChange={set("sme_status")}>
              <option value="">모름</option>
              <option value="certified">중소기업확인서 보유</option>
              <option value="expected">중소기업 예정(확인서 없음)</option>
            </select>
          </label>
          {form.sme_status === "certified" && (
            <label title="중소기업 기준은 해마다 바뀌어 확인서에 유효기간이 있습니다. 보통 다음 해 3월 31일까지입니다.">
              확인서 유효기간(끝나는 날)
              <input type="date" aria-label="중소기업확인서 유효기간(끝나는 날)" value={form.sme_cert_valid_until} onChange={set("sme_cert_valid_until")} aria-describedby={cid("sme-valid-hint", 0)} />
              <span id={cid("sme-valid-hint", 0)} className="muted field-hint">
                비우면 유효한 것으로 봅니다. 마감일 전에 끝나면 새 확인서가 필요하다고 알려 드립니다.
              </span>
            </label>
          )}
        </div>
      </section>

      <section className="field-group" aria-label="업력과 대표자">
        <h3 className="field-group-title">
          업력·대표자 <span className="muted">둘 중 하나만 넣어도 됩니다</span>
        </h3>
        <div className="grid">
          <div className="field-pair">
            {!compact && (
              <>
                <label>
                  사업 개시일
                  <input type="date" aria-label="사업 개시일" value={form.business_start_date} onChange={set("business_start_date")} />
                </label>
                <span className="pair-or" aria-hidden="true">
                  또는
                </span>
              </>
            )}
            <label>
              업력(년)
              <input type="number" aria-label="업력(년)" min={0} step="0.5" value={form.business_age_years} onChange={set("business_age_years")} placeholder="모름" />
            </label>
          </div>
          <div className="field-pair">
            {!compact && (
              <>
                <label>
                  대표자 생년월일
                  <input type="date" aria-label="대표자 생년월일" value={form.birth_date} onChange={set("birth_date")} />
                </label>
                <span className="pair-or" aria-hidden="true">
                  또는
                </span>
              </>
            )}
            <label>
              대표자 만 나이
              <input type="number" aria-label="대표자 만 나이" min={0} max={120} value={form.founder_age} onChange={set("founder_age")} placeholder="모름" />
            </label>
          </div>
        </div>
      </section>

      <section className="field-group" aria-label="규모">
        <h3 className="field-group-title">규모</h3>
        <div className="grid">
          <label>
            상시 근로자 수
            <span className="input-unit">
              <input type="number" aria-label="상시 근로자 수(명)" min={0} step="1" value={form.employees} onChange={set("employees")} placeholder="모름" />
              <span aria-hidden="true">명</span>
            </span>
          </label>
          <label>
            최근 매출액
            <span className="input-unit">
              <input type="number" aria-label="최근 매출액(백만원)" min={0} step="1" value={form.revenue_million} onChange={set("revenue_million")} placeholder="모름" />
              <span aria-hidden="true">백만원</span>
            </span>
          </label>
        </div>
      </section>

      <section className="field-group" aria-label="신청 대상">
        <fieldset className="plain choice-set">
          <legend className="field-group-title">
            신청 대상 <span className="muted">여러 개 선택 · 하나라도 맞으면 충족 · 기업이면 &lsquo;일반기업&rsquo;을 고르세요</span>
          </legend>
          <div className="choice-chips">
            {APPLICANT_TYPES.map((t, i) => (
              <label className="check choice" key={t} htmlFor={cid("applicant", i)}>
                <input id={cid("applicant", i)} type="checkbox" aria-label={`신청 대상: ${t}`} checked={form.applicant_type.includes(t)} onChange={() => toggle(t)} /> {t}
              </label>
            ))}
          </div>
        </fieldset>
        {/* 자주 안 쓰는 항목은 접어 둔다(고른 것이 있으면 펼쳐 둔다). 2026-12-03 사용자 결정, 팀 검토 전 */}
        <details className="more-fields" open={picked > 0 || undefined}>
          <summary>
            기업 형태·보유 인증 <span className="muted">(선택{picked ? ` · ${picked}개 고름` : ", 안 고르면 모름"})</span>
          </summary>
          {checks("business_types", BUSINESS_TYPES, "기업 형태(여러 개 선택, 안 고르면 모름)")}
          {checks("certifications", CERTIFICATIONS, "보유 인증·확인(여러 개 선택, 안 고르면 모름)")}
        </details>
      </section>
    </div>
  );
}
