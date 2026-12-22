# 배포·예약 스크립트가 같이 쓰는 함수(source로 읽는다). 저장소 루트에서 부른다.
# 여기 함수는 실패해도 부른 스크립트를 멈추지 않는다. 비밀 값·주소는 출력하지 않는다.

# 관리자 메일(파이프라인 컨테이너의 SES). .env가 없거나 docker가 죽었으면 보내지 못하고 로그만 남는다.
# 그 경우는 record_task 기록이 오래된 것으로 Grafana 알림(jiwongak-task-stale)이 울린다.
admin_notify() {  # $1 제목, $2 본문
  local image
  image="$(cat .deploy_image 2>/dev/null || echo jiwongak-api:latest)"
  API_IMAGE="$image" timeout 180 docker compose --env-file .env -f deploy/aws/docker-compose.yml --profile pipeline \
    run --rm -T pipeline python -m tools.pipeline.notify --subject "$1" --body "$2" </dev/null \
    || echo "!! 알림 보내기 실패(로그만 남김)"
}

# 예약 작업 결과를 data/pipeline/status/에 남긴다. API가 읽어 지표로 낸다(api/core/host_metrics.py).
#   <작업>.last = "<종료 코드> <끝난 시각>", <작업>.ok = "<마지막 성공 시각>"
record_task() {  # $1 작업 이름, $2 종료 코드, $3 성공으로 볼 종료 코드들(공백으로 나눔)
  local dir=data/pipeline/status now
  now="$(date +%s)"
  mkdir -p "$dir" 2>/dev/null || return 0
  { printf '%s %s\n' "$2" "$now" > "$dir/$1.last.tmp" && mv -f "$dir/$1.last.tmp" "$dir/$1.last"; } 2>/dev/null || true
  case " ${3:-0} " in *" $2 "*)
    { printf '%s\n' "$now" > "$dir/$1.ok.tmp" && mv -f "$dir/$1.ok.tmp" "$dir/$1.ok"; } 2>/dev/null || true ;;
  esac
}
