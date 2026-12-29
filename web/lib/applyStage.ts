"use client";
// 관심 공고의 신청 단계·메모(2026-12-16 사용자 결정, 팀 검토 전). 단계 값은 DB(saved_notices.stage)와 같다.
// 로그인해서 관심 공고를 서버에 두면 단계·메모도 서버(PATCH /api/me/saved-notices/{id})에 둔다.
// 로그인하지 않았거나 서버를 못 쓰면 이 기기 브라우저(localStorage)에 두고, 로그인하면 한 번 서버로 올린다.
import { useCallback, useEffect, useMemo, useState } from "react";

import { patchSavedOnServer, useSaved, type SavedNotice } from "@/lib/local";

export const STAGES = ["saved", "preparing", "submitted", "selected", "rejected"] as const;
export type Stage = (typeof STAGES)[number];
export type StageEntry = { stage: Stage; memo: string };
export type StageMap = Record<string, StageEntry>;

/** 보드 칸. 선정·미선정은 '결과' 한 칸에 모은다 */
export const COLUMNS = ["saved", "preparing", "submitted", "result"] as const;
export type Column = (typeof COLUMNS)[number];
export const COLUMN_LABEL: Record<Column, string> = { saved: "저장", preparing: "준비 중", submitted: "제출 완료", result: "결과" };
export const STAGE_LABEL: Record<Stage, string> = { saved: "저장", preparing: "준비 중", submitted: "제출 완료", selected: "선정", rejected: "미선정" };
export const columnOf = (s: Stage): Column => (s === "selected" || s === "rejected" ? "result" : s);
export const MEMO_MAX = 300;
export const selectionResultHref = (noticeId: string) => `/notices/${encodeURIComponent(noticeId)}#glance-selection-result`;

const KEY = "jiwongak.applyStage.v1";
const EVENT = "jiwongak:applyStage";
const DRAFT_PREFIX = "jiwongak.draft.v1:"; // ApplyDraft의 임시 저장 키(공고ID|파일)

export function isStage(v: unknown): v is Stage {
  return typeof v === "string" && (STAGES as readonly string[]).includes(v);
}

/** 브라우저에 둔 값을 검사해 쓸 수 있는 항목만 남긴다. 12-16 첫 형식(interest·result+outcome)도 읽는다 */
export function parseStages(raw: string | null): StageMap {
  if (!raw) return {};
  try {
    const d = JSON.parse(raw) as unknown;
    if (!d || typeof d !== "object" || Array.isArray(d)) return {};
    const out: StageMap = {};
    for (const [id, v] of Object.entries(d as Record<string, unknown>)) {
      const e = v as { stage?: unknown; outcome?: unknown; memo?: unknown } | null;
      if (!e) continue;
      let stage: Stage | null = isStage(e.stage) ? e.stage : null;
      if (e.stage === "interest") stage = "saved";
      if (e.stage === "result") stage = e.outcome === "selected" || e.outcome === "rejected" ? e.outcome : "submitted";
      if (!stage) continue;
      const memo = typeof e.memo === "string" ? e.memo.slice(0, MEMO_MAX) : "";
      if (stage === "saved" && !memo) continue;
      out[id] = { stage, memo };
    }
    return out;
  } catch {
    return {};
  }
}

/** 한 공고의 단계·메모를 바꾼 새 목록. 저장 단계에 메모도 없으면 항목을 없앤다 */
export function withEntry(map: StageMap, id: string, patch: { stage?: Stage; memo?: string }): StageMap {
  const prev = map[id] ?? { stage: "saved" as Stage, memo: "" };
  const next: StageEntry = { stage: patch.stage ?? prev.stage, memo: (patch.memo ?? prev.memo).slice(0, MEMO_MAX) };
  const { [id]: _drop, ...rest } = map;
  return next.stage === "saved" && !next.memo ? rest : { ...rest, [id]: next };
}

/** 서버 목록(관심 공고 사본)의 단계·메모를 같은 모양으로 */
export function fromServer(items: SavedNotice[]): StageMap {
  const out: StageMap = {};
  for (const n of items) {
    const stage = isStage(n.stage) ? n.stage : "saved";
    const memo = n.memo ?? "";
    if (stage !== "saved" || memo) out[n.notice_id] = { stage, memo };
  }
  return out;
}

/** 이 기기 값 중 서버로 올릴 것: 서버 목록에 있고, 서버에는 아직 단계·메모가 없는 공고 */
export function toUpload(local: StageMap, server: StageMap, savedIds: string[]): [string, StageEntry][] {
  const ids = new Set(savedIds);
  return Object.entries(local).filter(([id]) => ids.has(id) && !server[id]);
}

export const stageOf = (map: StageMap, id: string): Stage => map[id]?.stage ?? "saved";

/** A local-only stage does not change the server's email reminder plan. */
export function deadlineAlertStatus(stage: Stage, mode: "server" | "local"): string | null {
  if (stage === "saved" || stage === "preparing") return null;
  return mode === "server" ? "마감 알림 제외" : "기기 저장 상태 · 서버 알림 제외 미적용";
}

/** 다음 단계. 제출 완료 다음은 결과(선정·미선정)를 고르게 하므로 없음 */
export function nextStage(s: Stage): Stage | null {
  return s === "saved" ? "preparing" : s === "preparing" ? "submitted" : null;
}
export function prevStage(s: Stage): Stage | null {
  return s === "preparing" ? "saved" : s === "submitted" ? "preparing" : s === "selected" || s === "rejected" ? "submitted" : null;
}

/** 이 공고에 임시 저장한 신청서 초안이 있는지(키 목록만 본다) */
export function hasDraft(keys: string[], noticeId: string): boolean {
  const p = `${DRAFT_PREFIX}${noticeId}|`;
  return keys.some((k) => k.startsWith(p));
}

export function draftKeys(): string[] {
  try {
    return Object.keys(window.localStorage).filter((k) => k.startsWith(DRAFT_PREFIX));
  } catch {
    return [];
  }
}

function loadLocal(): StageMap {
  try {
    return parseStages(window.localStorage.getItem(KEY));
  } catch {
    return {};
  }
}
function storeLocal(map: StageMap) {
  try {
    if (Object.keys(map).length) window.localStorage.setItem(KEY, JSON.stringify(map));
    else window.localStorage.removeItem(KEY);
  } catch {
    /* 저장소를 못 쓰면 이번 화면에서만 바뀐다 */
  }
  window.dispatchEvent(new Event(EVENT));
}

let uploading = false; // 이 기기 값을 서버로 올리는 중(같은 화면의 여러 훅이 겹쳐 올리지 않게)
const tried = new Set<string>(); // 이번 화면에서 올려 본 공고(실패해도 다시 돌지 않게. 다음 방문에 다시 시도)

/** 신청 단계 목록과 바꾸기. 서버 저장이면 관심 공고 사본에서 읽고 PATCH로 쓴다 */
export function useApplyStages() {
  const { saved, mode } = useSaved();
  const [local, setLocal] = useState<StageMap>({});
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const sync = () => {
      setLocal(loadLocal());
      setReady(true);
    };
    sync();
    window.addEventListener(EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);
  const server = useMemo(() => fromServer(saved), [saved]);

  // 로그인 뒤 처음: 이 기기에 둔 단계·메모를 서버로 올리고, 올린 것과 관심 공고에 없는 것은 이 기기에서 지운다
  useEffect(() => {
    if (mode !== "server" || uploading || saved.length === 0 || Object.keys(local).every((id) => tried.has(id))) return;
    uploading = true;
    (async () => {
      const start = loadLocal();
      let left = start;
      for (const [id, e] of toUpload(left, server, saved.map((n) => n.notice_id))) {
        tried.add(id);
        const ok = await patchSavedOnServer(id, { stage: e.stage, memo: e.memo });
        if (ok) left = withEntry(left, id, { stage: "saved", memo: "" });
      }
      const ids = new Set(saved.map((n) => n.notice_id));
      for (const id of Object.keys(left)) {
        tried.add(id);
        if (!ids.has(id) || server[id]) left = withEntry(left, id, { stage: "saved", memo: "" });
      }
      if (JSON.stringify(left) !== JSON.stringify(start)) storeLocal(left);
    })().finally(() => (uploading = false));
  }, [mode, local, server, saved]);

  const map = mode === "server" ? server : local;
  const update = useCallback(
    (id: string, patch: { stage?: Stage; memo?: string }) => {
      if (mode === "server") {
        void patchSavedOnServer(id, patch).then((ok) => {
          if (ok === null) window.alert("저장됐는지 확인하지 못했습니다. 잠시 뒤 화면을 새로 고쳐 확인해 주세요.");
          else if (!ok) window.alert("서버에 저장하지 못했습니다. 잠시 뒤 다시 시도하세요.");
        });
      } else storeLocal(withEntry(loadLocal(), id, patch));
    },
    [mode],
  );
  const setStage = useCallback((id: string, stage: Stage) => update(id, { stage }), [update]);
  const setMemo = useCallback((id: string, memo: string) => update(id, { memo }), [update]);
  return { map, ready, mode, setStage, setMemo };
}
