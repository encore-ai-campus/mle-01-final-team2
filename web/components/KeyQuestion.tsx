"use client";
// 공고 찾기 결과 위의 질문 하나. 답을 고르면 조건 칸에 넣고 바로 다시 찾는다.
import { useState } from "react";

import RegionSelect from "@/components/RegionSelect";
import { ASKS, validNumber, whyLine, type KeyQuestion as Question } from "@/lib/keyQuestion";
import type { ProfileForm } from "@/lib/profile";

type Props = { question: Question; region: string; disabled: boolean; onAnswer: (patch: Partial<ProfileForm>) => void };

export default function KeyQuestion({ question, region, disabled, onAnswer }: Props) {
  const [text, setText] = useState("");
  const [place, setPlace] = useState(region);
  const ask = ASKS[question.field];
  if (!ask) return null;
  const { number } = ask;
  const ready = number ? validNumber(text, number.max) : place !== "" && place !== region;
  const answer = number ? number.patch(text.trim()) : { region: place };
  return (
    <section className="key-question" aria-label="하나만 더 답하기">
      <span className="key-question-tag">하나만 더 답해 주세요</span>
      <strong className="key-question-title">{ask.title}</strong>
      <p className="muted">{whyLine(question)}</p>
      {ask.choices && (
        <div className="choice-chips">
          {ask.choices.map((c) => (
            <button key={c.label} type="button" disabled={disabled} onClick={() => onAnswer(c.patch)}>
              {c.label}
            </button>
          ))}
        </div>
      )}
      {(number || ask.region) && (
        <form
          className="row key-question-form"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            if (ready && !disabled) onAnswer(answer);
          }}
        >
          {number ? (
            <label className="check">
              {number.label}
              <input type="number" min={0} max={number.max} step="any" inputMode="decimal" aria-label={`질문 답: ${number.label}`} value={text} onChange={(e) => setText(e.target.value)} />
              {number.unit}
            </label>
          ) : (
            <RegionSelect value={place} onChange={(e) => setPlace(e.target.value)} label="사업장 지역" emptyLabel="시·도 선택" />
          )}
          <button type="submit" className="primary" disabled={disabled || !ready}>
            넣고 다시 찾기
          </button>
        </form>
      )}
    </section>
  );
}
