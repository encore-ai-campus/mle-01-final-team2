"""API 컨테이너 안에서 준비 상태를 본다. deploy.sh·pipeline.sh가 표준 입력으로 넘긴다.

  docker compose ... exec -T api python - [기대 스냅숏] < deploy/aws/ready_check.py

- /health/ready가 200이면 통과. 되돌린 옛 이미지에는 이 주소가 없으므로(404) /health로 본다
- 스냅숏을 주면 /api/meta의 데이터 버전도 같아야 한다
- 종료 코드 0 통과, 1 실패. 실패 이유는 코드 한 줄만 찍는다(응답 본문·설정 값은 찍지 않는다)
"""
import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"


def get(path, timeout):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return json.load(r)


def main(argv):
    try:
        try:
            get("/health/ready", 30)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                try:
                    reason = str(json.load(e).get("reason"))[:40]
                except ValueError:
                    reason = "UNKNOWN"
                print(f"not ready: {reason}")
                return 1
            get("/health", 5)
        if len(argv) > 1 and get("/api/meta", 60)["versions"]["data"] != argv[1]:
            print("data version mismatch")
            return 1
    except Exception as e:  # noqa: BLE001
        print(f"no response: {type(e).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
