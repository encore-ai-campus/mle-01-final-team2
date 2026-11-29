#!/usr/bin/env bash
# AWS 배포 전 확인(읽기만 한다. 아무것도 만들거나 바꾸지 않는다). 사용자 결정(2026-11-29, 팀 검토 전)
#
#   bash deploy/aws/preflight.sh [보안그룹ID]
#
# 1) 지금 쓰는 AWS 계정·사용자·리전을 보여 주고 "yes"를 쳐야 넘어간다(엉뚱한 계정·리전에 배포하지 않게)
# 2) 보안 그룹을 주면 22번(SSH)이 내 IP/32에만 열렸는지, 8000이 닫혔는지 본다
# 3) 저장소와 .env에 AWS 키(AKIA…/ASIA…, AWS_SECRET_ACCESS_KEY)나 .pem 파일이 없는지 본다
#    AWS 키는 ~/.aws/credentials(aws configure)나 EC2 IAM 역할로만 쓴다. .pem은 저장소 밖에 둔다
set -euo pipefail
cd "$(dirname "$0")/../.."
SG="${1:-}"
EXPECT_REGION="${EXPECT_REGION:-ap-northeast-2}"
fail=0

command -v aws >/dev/null || { echo "aws CLI가 없다(설치 후 aws configure)"; exit 1; }

echo "== 1. 계정·리전"
ident="$(aws sts get-caller-identity --output text --query '[Account,Arn]')" || { echo "자격 증명 없음: aws configure 또는 aws sso login"; exit 1; }
region="$(aws configure get region || true)"
region="${AWS_REGION:-${AWS_DEFAULT_REGION:-$region}}"
echo "계정·사용자: $ident"
echo "리전: ${region:-<없음>} (기대값 $EXPECT_REGION)"
[ "$region" = "$EXPECT_REGION" ] || { echo "!! 리전이 기대값과 다르다"; fail=1; }
case "$ident" in *":root"*) echo "!! 루트 계정이다. IAM 사용자(MFA)로 바꾼다"; fail=1 ;; esac

echo "== 2. 비밀값이 파일에 없는지"
if [ -f .env ] && grep -Eq '^(AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|AWS_SESSION_TOKEN)=' .env; then
  echo "!! .env에 AWS 키가 있다. 지우고 aws configure나 IAM 역할을 쓴다"; fail=1
fi
if git grep -nIE '(AKIA|ASIA)[0-9A-Z]{16}|aws_secret_access_key' -- . ':!deploy/aws/preflight.sh' >/dev/null 2>&1; then
  echo "!! 추적 파일에 AWS 키 모양 문자열이 있다:"; git grep -nIlE '(AKIA|ASIA)[0-9A-Z]{16}|aws_secret_access_key' -- . ':!deploy/aws/preflight.sh'; fail=1
fi
if git ls-files | grep -Eq '\.pem$|id_rsa'; then echo "!! .pem/개인 키가 저장소에 있다"; fail=1; fi
git check-ignore -q .env || { echo "!! .env가 .gitignore에 없다"; fail=1; }

if [ -n "$SG" ]; then
  echo "== 3. 보안 그룹 $SG"
  myip="$(curl -fsS https://checkip.amazonaws.com | tr -d '[:space:]')"
  ssh_cidrs="$(aws ec2 describe-security-groups --group-ids "$SG" --output text \
    --query 'SecurityGroups[0].IpPermissions[?FromPort<=`22` && ToPort>=`22`].IpRanges[].CidrIp')"
  echo "내 IP: $myip, 22번 허용: ${ssh_cidrs:-<없음>}"
  for c in $ssh_cidrs; do [ "$c" = "$myip/32" ] || { echo "!! 22번이 $c 에도 열렸다(내 IP/32만)"; fail=1; }; done
  open8000="$(aws ec2 describe-security-groups --group-ids "$SG" --output text \
    --query 'SecurityGroups[0].IpPermissions[?FromPort<=`8000` && ToPort>=`8000`].IpRanges[].CidrIp')"
  [ -z "$open8000" ] || { echo "!! 8000이 열렸다($open8000). Caddy(80·443)만 연다"; fail=1; }
else
  echo "== 3. 보안 그룹: 건너뜀(ID를 주면 22·8000을 본다)"
fi

[ "$fail" = 0 ] || { echo "문제가 있어 멈춘다"; exit 1; }
read -r -p "위 계정·리전에 배포한다. 맞으면 yes: " ok
[ "$ok" = "yes" ] || { echo "멈춤"; exit 1; }
echo "확인 끝. 다음: RUNBOOK §3"
