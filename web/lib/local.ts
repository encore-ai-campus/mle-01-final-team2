"use client";
// 이 기기 브라우저(localStorage)에만 두는 편의 기능: 관심 공고(★), 마지막 방문 시각(새 공고 표시), 저장 조건.
// 사용자 결정(2026-12-01, 팀 검토 전): 서버(Supabase) 표는 만들지 않고 서버로 보내지도 않는다. 저장소를 못 쓰면(사생활 보호 창 등) 조용히 건너뛴다.
import { useCallback, useEffect, useState } from "react";

import type { ProfileForm } from "@/lib/profile";
import { EMPTY_PROFILE } from "@/lib/profile";

const SAVED_KEY = "jiwongak.saved.v1";
const VISIT_KEY = "jiwongak.lastVisit.v1";
const BASELINE_KEY = "jiwongak.visitBaseline.v1"; // sessionStorage: 이번 방문에서 '새 공고'를 가르는 기준 시각
const COND_KEY = "jiwongak.savedProfile.v1";
const EVENT = "jiwongak:saved";

function read<T>(store: () => Storage, key: string): T | null {
  try {
    const raw = store().getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}
function write(store: () => Storage, key: string, v: unknown): boolean {
  try {
    if (v == null) store().removeItem(key);
    else store().setItem(key, JSON.stringify(v));
    return true;
  } catch {
    return false;
  }
}
const ls = () => window.localStorage;
const ss = () => window.sessionStorage;

/* ---------- 관심 공고 ---------- */
export type SavedNotice = {
  notice_id: string;
  title: string;
  deadline: string | null;
  source: string | null;
  organization?: string | null;
  saved_at: string;
};

export function loadSaved(): SavedNotice[] {
  const v = read<SavedNotice[]>(ls, SAVED_KEY);
  return Array.isArray(v) ? v.filter((x) => x && typeof x.notice_id === "string") : [];
}

function storeSaved(list: SavedNotice[]) {
  write(ls, SAVED_KEY, list);
  try {
    window.dispatchEvent(new Event(EVENT));
  } catch {
    /* 다른 컴포넌트에 알리지 못해도 저장은 됐다 */
  }
}

/** 관심 공고 목록과 토글. 같은 화면의 다른 별 버튼·배너도 함께 바뀐다(창 사이에는 storage 이벤트) */
export function useSaved() {
  const [saved, setSaved] = useState<SavedNotice[]>([]);
  useEffect(() => {
    const sync = () => setSaved(loadSaved());
    sync();
    window.addEventListener(EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);
  const isSaved = useCallback((id: string) => saved.some((x) => x.notice_id === id), [saved]);
  const toggle = useCallback((n: Omit<SavedNotice, "saved_at">) => {
    const cur = loadSaved();
    const next = cur.some((x) => x.notice_id === n.notice_id)
      ? cur.filter((x) => x.notice_id !== n.notice_id)
      : [...cur, { ...n, saved_at: new Date().toISOString() }];
    storeSaved(next);
  }, []);
  return { saved, isSaved, toggle };
}

/* ---------- 새 공고(마지막 방문 뒤) ---------- */
/**
 * 이번 방문의 기준 시각. 탭을 처음 열 때 지난 방문 시각을 기준으로 잡고 마지막 방문을 지금으로 바꾼다.
 * 같은 탭에서 화면을 옮겨 다녀도 기준은 그대로다. 처음 온 사람은 기준이 없어 '새 공고'를 표시하지 않는다.
 */
export function useVisitBaseline(): number | null {
  const [base, setBase] = useState<number | null>(null);
  useEffect(() => {
    const known = read<{ t: number | null }>(ss, BASELINE_KEY);
    if (known) {
      setBase(known.t);
      return;
    }
    const prev = read<number>(ls, VISIT_KEY);
    const t = typeof prev === "number" ? prev : null;
    write(ss, BASELINE_KEY, { t });
    write(ls, VISIT_KEY, Date.now());
    setBase(t);
  }, []);
  return base;
}

/** 공고 시각(게시 → 접수 시작 → 수집 순)이 기준 뒤면 새 공고 */
export function isNewSince(base: number | null, ...times: (string | null | undefined)[]): boolean {
  if (base == null) return false;
  const t = times.find((x) => x);
  if (!t) return false;
  const ms = Date.parse(t);
  return Number.isFinite(ms) && ms > base;
}

/* ---------- 저장 조건(이 기기에만) ---------- */
export type SavedCondition = { form: ProfileForm; saved_at: string };

export function loadCondition(): SavedCondition | null {
  const v = read<SavedCondition>(ls, COND_KEY);
  return v?.form ? { form: { ...EMPTY_PROFILE, ...v.form }, saved_at: v.saved_at } : null;
}
export const saveCondition = (form: ProfileForm) => write(ls, COND_KEY, { form, saved_at: new Date().toISOString() });
export const clearCondition = () => write(ls, COND_KEY, null);
