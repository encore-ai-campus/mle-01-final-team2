"use client";
// 관심 공고(/saved, 2026-12-16 사용자 결정, 팀 검토 전): 별표한 공고를 한곳에서 관리한다.
// 보드 = 신청 단계별 칸(저장·준비 중·제출 완료·결과), 달력 = 마감일. 예전 마이페이지 '관심 공고'와 '내 신청'을 합쳤다.
// 단계·메모는 로그인하면 내 계정(saved_notices.stage·memo), 아니면 이 기기 브라우저에 둔다(lib/applyStage). 카드를 끌지 않고 버튼으로 옮긴다.
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import DeadlineCalendar, { IcsButton } from "@/components/DeadlineCalendar";
import { DdayBadge } from "@/components/NoticeBits";
import {
  COLUMN_LABEL,
  COLUMNS,
  columnOf,
  deadlineAlertStatus,
  draftKeys,
  hasDraft,
  MEMO_MAX,
  nextStage,
  prevStage,
  selectionResultHref,
  STAGE_LABEL,
  stageOf,
  useApplyStages,
  type Column,
  type Stage,
  type StageEntry,
} from "@/lib/applyStage";
import { daysLeft, savedNoticeLink } from "@/lib/labels";
import { useSaved, type SavedNotice } from "@/lib/local";

const NEXT_LABEL: Partial<Record<Stage, string>> = { saved: "준비 시작", preparing: "제출 완료" };

function Card({ n, entry, draft, mode, onStage, onMemo, onRemove }: {
  n: SavedNotice;
  entry: StageEntry | undefined;
  draft: boolean;
  mode: "server" | "local";
  onStage: (s: Stage) => void;
  onMemo: (memo: string) => void;
  onRemove: () => void;
}) {
  const stage = entry?.stage ?? "saved";
  const [editing, setEditing] = useState(false);
  const [memo, setMemo] = useState(entry?.memo ?? "");
  useEffect(() => setMemo(entry?.memo ?? ""), [entry?.memo]);
  const left = daysLeft(n.deadline);
  const late = (stage === "saved" || stage === "preparing") && left != null && left < 0;
  const next = nextStage(stage);
  const prev = prevStage(stage);
  const href = `/notices/${encodeURIComponent(n.notice_id)}`;
  const done = stage === "selected" || stage === "rejected";
  const deadlineStatus = deadlineAlertStatus(stage, mode);
  const externalLink = savedNoticeLink({ stage, applyUrl: n.apply_url, detailUrl: n.detail_url, closed: left != null && left < 0 });
  return (
    <li className={`app-card${late ? " late" : ""}${done ? ` ${stage}` : ""}`}>
      <Link href={href} className="app-card-title" title={n.title}>
        {n.title}
      </Link>
      <div className="app-card-meta">
        {stage === "saved" || stage === "preparing" ? (
          n.deadline ? <DdayBadge deadline={n.deadline} /> : <span>상시·미정</span>
        ) : done ? (
          <span className={`app-result ${stage}`}>{STAGE_LABEL[stage]}</span>
        ) : (
          <span>마감 {n.deadline ?? "상시·미정"}</span>
        )}
        {deadlineStatus && <span className="app-sub">{deadlineStatus}</span>}
        {n.organization && <span className="app-org">{n.organization}</span>}
      </div>
      {late && <div className="app-warn">마감일이 지났습니다. 원문에서 연장 여부를 확인하세요.</div>}
      {externalLink && (
        <div className="app-links">
          <a href={externalLink.href} target="_blank" rel="noreferrer">{externalLink.label}</a>
        </div>
      )}
      {stage === "preparing" && (
        <div className="app-links">
          <Link href={`/apply/${encodeURIComponent(n.notice_id)}`}>{draft ? "초안 이어 쓰기" : "신청서 초안 쓰기"}</Link>
          <Link href={`${href}#docs`}>제출 서류</Link>
        </div>
      )}
      {stage === "submitted" && (
        <div className="app-links">
          <Link href={selectionResultHref(n.notice_id)}>선정 결과 발표 일정</Link>
        </div>
      )}
      {editing ? (
        <div className="app-memo-edit">
          <textarea
            value={memo}
            maxLength={MEMO_MAX}
            rows={3}
            aria-label="메모"
            placeholder="예: 담당자 통화 12/18, 재무제표 회계사 요청"
            onChange={(e) => setMemo(e.target.value)}
          />
          <div className="row">
            <button
              type="button"
              className="primary"
              onClick={() => {
                onMemo(memo.trim());
                setEditing(false);
              }}
            >
              저장
            </button>
            <button type="button" onClick={() => (setMemo(entry?.memo ?? ""), setEditing(false))}>
              취소
            </button>
          </div>
        </div>
      ) : entry?.memo ? (
        <button type="button" className="app-memo" onClick={() => setEditing(true)} title="메모 고치기">
          {entry.memo}
        </button>
      ) : null}
      <div className="app-actions">
        {prev && (
          <button type="button" className="link app-sub" onClick={() => onStage(prev)} aria-label={`${STAGE_LABEL[prev]}(으)로 되돌리기`}>
            ←
          </button>
        )}
        {!editing && !entry?.memo && (
          <button type="button" className="link app-sub" onClick={() => setEditing(true)}>
            메모
          </button>
        )}
        <button type="button" className="link app-sub" onClick={onRemove}>
          빼기
        </button>
        {next && (
          <button type="button" className="app-next" onClick={() => onStage(next)}>
            {NEXT_LABEL[stage]} →
          </button>
        )}
        {stage === "submitted" && (
          <span className="app-next-pair">
            <button type="button" onClick={() => onStage("selected")}>
              선정
            </button>
            <button type="button" onClick={() => onStage("rejected")}>
              미선정
            </button>
          </span>
        )}
      </div>
    </li>
  );
}

export default function SavedBoard() {
  const { saved, mode, toggle } = useSaved();
  const { map, ready, setStage, setMemo } = useApplyStages();
  const [view, setView] = useState<"board" | "calendar">("board");
  const [keys, setKeys] = useState<string[]>([]);
  useEffect(() => setKeys(draftKeys()), [saved, map]);
  const columns = useMemo(() => {
    const by: Record<Column, SavedNotice[]> = { saved: [], preparing: [], submitted: [], result: [] };
    for (const n of saved) by[columnOf(stageOf(map, n.notice_id))].push(n);
    const order = (a: SavedNotice, b: SavedNotice) => (daysLeft(a.deadline) ?? 1e9) - (daysLeft(b.deadline) ?? 1e9);
    by.saved.sort(order);
    by.preparing.sort(order);
    const recent = (a: SavedNotice, b: SavedNotice) => b.saved_at.localeCompare(a.saved_at);
    by.submitted.sort(recent);
    by.result.sort(recent);
    return by;
  }, [saved, map]);
  // 경고 한 줄: 아직 제출 전인 공고 중 7일 안 마감·마감 지남
  const open = [...columns.saved, ...columns.preparing].map((n) => daysLeft(n.deadline)).filter((d): d is number => d != null);
  const dueSoon = open.filter((d) => d >= 0 && d <= 7).length;
  const overdue = columns.preparing.filter((n) => (daysLeft(n.deadline) ?? 0) < 0).length;
  const remove = (n: SavedNotice) => {
    if (window.confirm(`'${n.title}'을(를) 관심 공고에서 뺄까요?`)) toggle(n);
  };

  const head = (
    <div className="saved-head">
      <h1>
        관심 공고 {ready && <span className="h-count">{saved.length}</span>}
      </h1>
      {ready && saved.length > 0 && (
        <div className="row saved-tools">
          <div className="seg" role="radiogroup" aria-label="보기">
            {(["board", "calendar"] as const).map((v) => (
              <label key={v} className={`seg-opt${view === v ? " on" : ""}`}>
                <input type="radio" name="saved-view" checked={view === v} onChange={() => setView(v)} />
                {v === "board" ? "신청 단계" : "마감 달력"}
              </label>
            ))}
          </div>
          <IcsButton items={saved} filename="jiwongak-deadlines.ics" label="캘린더로 내보내기" />
        </div>
      )}
    </div>
  );

  if (!ready) return head;
  if (saved.length === 0) {
    return (
      <>
        {head}
        <section className="panel muted">
          아직 관심 공고가 없습니다. <Link href="/find">공고 찾기</Link>에서 공고의 ☆를 누르면 여기에 모이고, 신청 준비부터 결과까지 관리할 수 있습니다.
        </section>
      </>
    );
  }
  return (
    <>
      {head}
      {(dueSoon > 0 || overdue > 0) && (
        <div className="app-alert" role="status">
          {dueSoon > 0 && (
            <span>
              <strong>{dueSoon}건</strong>이 7일 안에 마감됩니다
            </span>
          )}
          {overdue > 0 && (
            <span>
              준비 중 <strong>{overdue}건</strong>은 마감일이 지났습니다
            </span>
          )}
        </div>
      )}
      {view === "calendar" ? (
        <DeadlineCalendar items={saved} />
      ) : (
        <div className="app-board">
          {COLUMNS.map((s) => (
            <section key={s} className={`app-col col-${s}`} aria-labelledby={`col-${s}`}>
              <h2 id={`col-${s}`}>
                {COLUMN_LABEL[s]} <span className="h-count">{columns[s].length}</span>
              </h2>
              {columns[s].length === 0 ? (
                <div className="app-empty">{s === "saved" ? "새로 별표한 공고가 여기에 옵니다" : "없음"}</div>
              ) : (
                <ul>
                  {columns[s].map((n) => (
                    <Card
                      key={n.notice_id}
                      n={n}
                      entry={map[n.notice_id]}
                      draft={hasDraft(keys, n.notice_id)}
                      mode={mode}
                      onStage={(st) => setStage(n.notice_id, st)}
                      onMemo={(m) => setMemo(n.notice_id, m)}
                      onRemove={() => remove(n)}
                    />
                  ))}
                </ul>
              )}
            </section>
          ))}
        </div>
      )}
      <p className="muted app-foot">
        {mode === "server"
          ? "관심 공고와 신청 단계·메모는 내 계정에 저장됩니다. 마감 30일이 지난 '저장'·'준비 중' 공고는 자동으로 정리됩니다."
          : "관심 공고와 신청 단계·메모는 이 기기 브라우저에만 있습니다. 로그인하면 내 계정에 저장되어 다른 기기에서도 보입니다."}
      </p>
    </>
  );
}

/** 공고 상세용: 신청 단계 표시와 '신청 준비 시작'. 관심 공고가 아니면 함께 저장한다 */
export function ApplyStageButton({ notice }: { notice: Omit<SavedNotice, "saved_at"> }) {
  const { isSaved, toggle } = useSaved();
  const { map, setStage } = useApplyStages();
  const stage = stageOf(map, notice.notice_id);
  if (isSaved(notice.notice_id) && stage !== "saved") {
    return (
      <Link href="/saved" className="btn">
        신청 단계: {STAGE_LABEL[stage]}
      </Link>
    );
  }
  return (
    <button
      type="button"
      className="primary"
      onClick={async () => {
        if (!isSaved(notice.notice_id)) await toggle(notice); // 서버 저장이면 관심 공고에 들어간 뒤에 단계를 바꾼다
        setStage(notice.notice_id, "preparing");
      }}
      title="관심 공고에 저장하고 '준비 중'으로 둡니다"
    >
      신청 준비 시작
    </button>
  );
}
