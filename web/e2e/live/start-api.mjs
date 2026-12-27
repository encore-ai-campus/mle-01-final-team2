// 실제 연결 시험용 API 실행기. 진짜 FastAPI를 띄우되 운영에 쓰거나 돈이 나가는 길은 모두 비운다.
// 필요한 값: E2E_ENV_FILE(키가 든 .env 경로), E2E_INDEX_DIR(검색 색인 폴더), E2E_PYTHON(없으면 python)
// 키 파일에서는 아래 이름만 골라 자식 프로세스에 넘긴다. 값은 화면이나 파일에 쓰지 않는다.
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const PICK = /^(NEO4J_(URI|USERNAME|PASSWORD|DATABASE)|VLLM_[A-Z0-9_]+)$/;
const { E2E_ENV_FILE, E2E_INDEX_DIR, E2E_PYTHON = "python", E2E_API_PORT = "8107" } = process.env;
if (!E2E_ENV_FILE || !E2E_INDEX_DIR) {
  console.error("E2E_ENV_FILE과 E2E_INDEX_DIR을 정해 주세요. 쓰는 법: docs/evaluation/EVAL_브라우저E2E_20261227.md");
  process.exit(1);
}

const picked = {};
for (const line of readFileSync(E2E_ENV_FILE, "utf-8").split(/\r?\n/)) {
  const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$/);
  if (m && PICK.test(m[1])) picked[m[1]] = m[2].replace(/^(["'])(.*)\1$/, "$2");
}
if (!picked.NEO4J_URI) {
  console.error("E2E_ENV_FILE에 NEO4J_URI가 없습니다. 그래프 DB 없이는 실제 연결 시험이 아닙니다.");
  process.exit(1);
}
picked.VLLM_MAX_CONCURRENCY = "2"; // 9B 동시 요청 상한

const env = {
  ...process.env,
  ...picked,
  PYTHONUTF8: "1",
  RAG_INDEX_DIR: resolve(E2E_INDEX_DIR),
  RAG_GRAPH_BOOST: "0",
  APP_WARMUP: "0",
  // 로그인: 로컬에서만 되는 개발용 사용자. 관리자 권한은 주지 않는다
  APP_ENV: "local",
  APP_DEV_AUTH: "1",
  DEV_ADMIN: "",
  // 저장: Supabase를 비워 메모리 저장소만 쓴다. 상담 넘기기 기록도 끈다
  SUPABASE_URL: "",
  SUPABASE_SECRET_KEY: "",
  SUPABASE_SERVICE_ROLE_KEY: "",
  CHAT_HANDOFF: "0",
  // 비용·대체 모델: OpenAI로 넘어가지 않게 한다(9B가 없으면 없는 대로 드러나야 한다)
  OPENAI_API_KEY: "",
  OPEN_API: "",
  // 추적 기록을 밖으로 보내지 않는다
  LANGFUSE_ENABLED: "0",
  LANGFUSE_PUBLIC_KEY: "",
  LANGFUSE_SECRET_KEY: "",
  // 여러 시나리오가 한 사용자로 이어 묻는다. 분당 횟수 제한은 이 시험의 대상이 아니다
  APP_CHAT_LIMIT_PER_MIN: "60",
};
const child = spawn(E2E_PYTHON, ["-m", "uvicorn", "api.main:app", "--port", E2E_API_PORT], { cwd: resolve(import.meta.dirname, "../../.."), env, stdio: "inherit" });
child.on("exit", (code) => process.exit(code ?? 1));
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => child.kill());
