"use client";
// 메일로 접수하는 공고: 받는 사람·제목·본문 초안을 채워 사용자의 메일 프로그램을 연다. 우리 서버는 메일을 보내지 않는다.
import { useState } from "react";

import { mailDraft, type MailSubmit as Info, mailtoHref } from "@/lib/mailSubmit";

export default function MailSubmit({ notice, info }: { notice: { title: string; organization?: string | null }; info: Info }) {
  const first = mailDraft(notice);
  const [to, setTo] = useState(info.addresses.length === 1 ? info.addresses[0] : ""); // 여럿이면 사용자가 고른다
  const [subject, setSubject] = useState(first.subject);
  const [body, setBody] = useState(first.body);
  const [msg, setMsg] = useState("");

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(`받는 사람: ${to || info.addresses.join(", ")}\n제목: ${subject}\n\n${body}`);
      setMsg("복사했습니다. 쓰는 메일에 붙여 넣으세요.");
    } catch {
      setMsg("복사하지 못했습니다. 글을 직접 골라 복사해 주세요.");
    }
  };

  return (
    <details className="panel mail-submit">
      <summary>
        <b>메일로 접수하는 공고입니다</b> <span className="muted">메일 초안 열기</span>
      </summary>
      <div className="banner info">
        지원각은 메일을 보내지 않습니다. 메일 프로그램이 열리면 <b>신청서 파일을 직접 첨부</b>하고, 내용을 확인한 뒤 직접 보내세요.
      </div>
      <div className="muted">공고의 신청 방법</div>
      <p className="mail-method">{info.method}</p>
      {info.alsoOnline && <div className="banner">온라인 접수도 적혀 있습니다. 둘 중 하나만 하면 되는지, 둘 다 해야 하는지 공고 원문에서 확인하세요.</div>}
      {info.rules.length > 0 && <div className="banner">제목이나 파일 이름 규칙이 있습니다: {info.rules.join(" / ")}</div>}
      {info.addresses.length > 1 ? (
        <label>
          받는 사람(지원 분야마다 다를 수 있으니 신청 방법을 보고 고르세요)
          <select value={to} onChange={(e) => setTo(e.target.value)}>
            <option value="">고르세요</option>
            {info.addresses.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
            <option value={info.addresses.join(",")}>모두에게</option>
          </select>
        </label>
      ) : (
        <div>
          받는 사람 <b>{to}</b>
        </div>
      )}
      <label>
        제목
        <input type="text" value={subject} maxLength={200} onChange={(e) => setSubject(e.target.value)} />
      </label>
      <label>
        본문
        <textarea rows={10} value={body} maxLength={1000} onChange={(e) => setBody(e.target.value)} />
      </label>
      <div className="row">
        {to ? (
          <a className="btn primary" href={mailtoHref(to, subject, body)}>
            내 메일 프로그램으로 열기
          </a>
        ) : (
          <span className="muted">받는 사람을 고르면 메일 프로그램을 열 수 있습니다.</span>
        )}
        <button type="button" onClick={copy}>
          초안 복사
        </button>
        {msg && (
          <span className="muted" role="status">
            {msg}
          </span>
        )}
      </div>
      <div className="muted">여기에 쓴 글은 저장하지 않습니다. 보낸 뒤에는 접수가 됐는지 담당 기관에 확인하세요.</div>
    </details>
  );
}
