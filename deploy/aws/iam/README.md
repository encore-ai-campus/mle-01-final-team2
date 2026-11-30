# 배포용 IAM (GitHub OIDC + SSM)

`.github/workflows/deploy-aws.yml`이 쓰는 역할 정의다. 만드는 순서는 `docs/GUIDE_배포점검_v0.1.md` §6-1.

| 파일 | 붙일 곳 | 내용 |
|---|---|---|
| `github-oidc-trust.json` | 배포 역할의 **신뢰 정책** | 이 저장소의 `production` 환경에서 도는 GitHub Actions만 역할을 맡을 수 있다 |
| `github-deploy-policy.json` | 배포 역할의 **권한 정책**(인라인) | `AWS-RunShellScript` 문서로, 태그 `Project=jiwongak`가 붙은 서버에만 명령을 보낸다. 결과 읽기 |

- `<ACCOUNT_ID>`(12자리), `<REGION>`(예: `ap-northeast-2`)을 바꿔 붙인다. 바꾼 파일은 저장소에 올리지 않는다(계정 번호)
- 서버(EC2)에는 따로 **인스턴스 역할**을 붙인다: AWS 관리형 정책 `AmazonSSMManagedInstanceCore` 하나
- 배포 역할에는 EC2를 만들거나 지우는 권한, IAM 권한이 없다. 액세스 키도 만들지 않는다
