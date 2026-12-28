"use client";
// '우리 모델만 쓰기' 스위치. 화면 여러 곳(챗봇 창·신청서 작성)에 있어도 같은 값을 보인다.
import { useEffect, useState } from "react";

import { OWN_MODEL_EVENT, ownModelOnly, setOwnModelOnly } from "@/lib/ownModel";

export default function OwnModelSwitch({ note }: { note: string }) {
  const [on, setOn] = useState(false);
  useEffect(() => {
    const read = () => setOn(ownModelOnly());
    read();
    window.addEventListener(OWN_MODEL_EVENT, read);
    window.addEventListener("storage", read); // 다른 탭에서 바꾼 값
    return () => {
      window.removeEventListener(OWN_MODEL_EVENT, read);
      window.removeEventListener("storage", read);
    };
  }, []);
  return (
    <label className="own-model">
      <input type="checkbox" role="switch" checked={on} onChange={(e) => setOwnModelOnly(e.target.checked)} />
      <span>
        <strong>우리 모델만 쓰기</strong> <span className="muted">{note}</span>
      </span>
    </label>
  );
}
