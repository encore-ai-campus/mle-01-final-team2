# AWS 인프라 테라폼

2026-11-30에 손으로(AWS 커넥터) 만든 서울 리전 리소스를 **새로 만들지 않고 import로 가져와** 코드로 관리한다. 사용자 결정(2026-12-01, 팀 검토 전).

## 무엇을 관리하나

| 파일 | 리소스 | 비고 |
|---|---|---|
| `network.tf` | VPC `jiwongak-vpc`, 서브넷 `jiwongak-public-2a`, 인터넷 게이트웨이, 라우팅 표·연결, 보안 그룹 `jiwongak-api`(80·443만) | VPC 기본 보안 그룹·기본 라우팅 표는 관리하지 않는다 |
| `compute.tf` | EC2 `jiwongak-api`(t3.small, gp3 20GB 암호화, IMDSv2), 탄력적 IP `52.78.78.0`·연결, ECR `jiwongak/api`·수명 주기(최근 10개) | EC2·탄력적 IP·ECR은 `prevent_destroy`. EC2는 AMI·user_data가 바뀌어도 다시 만들지 않는다 |
| `iam.tf` | 서버 역할 `jiwongak-ec2-ssm`, 배포 역할 `jiwongak-gha-deploy`, GitHub OIDC 공급자 | **읽기만**. 권한 변경은 사용자가 콘솔에서 한다(정책 원본 `deploy/aws/iam/`) |
| `imports.tf` | 위 리소스의 기존 ID | 한 번 가져온 뒤에는 아무 일도 하지 않는다 |

관리하지 않는 것: 서버 안의 `.env`·Docker·Caddy(배포 워크플로 `deploy-aws.yml`과 `deploy/aws/deploy.sh`가 맡는다), Vercel, Supabase, Aura.

## 처음 가져오기(한 번)

1. GitHub에서 plan 확인(권장, 키 없이)
   - 사용자가 콘솔에서 읽기 전용 역할을 만든다: IAM → Roles → Create role → Custom trust policy
     - 이름 예: `jiwongak-gha-tf-plan`
     - 신뢰 정책: `deploy/aws/iam/github-tf-plan-trust.json`(`<ACCOUNT_ID>` 바꿔 넣기)
     - 인라인 정책: `deploy/aws/iam/github-tf-plan-policy.json`(`<ACCOUNT_ID>`·`<REGION>` 바꿔 넣기). 읽기(Describe·Get)만 있다
   - 저장소 Variable `AWS_TF_PLAN_ROLE_ARN`에 역할 ARN을 넣는다
   - Actions → terraform → Run workflow. 요약이 **`N to import, 0 to add, 0 to change, 0 to destroy`**면 코드가 실제와 같다
   - 0이 아니면 apply하지 말고 `.tf`를 실제 값에 맞춘다(워크플로가 실패로 표시한다)
2. 가져오기(apply)
   - 이 PC에서 AWS 자격 증명이 있는 사람이 한다(`aws configure sso` 등, 키를 저장소·`.env`에 두지 않는다)
   - `cd infra/terraform` → `terraform init` → `terraform plan`(위와 같은 결과인지) → `terraform apply`
   - import만 일어나므로 실제 리소스는 바뀌지 않는다. 끝나면 `terraform.tfstate`가 생긴다

## 상태 파일

- 지금은 로컬 파일(`terraform.tfstate`, git 제외)이다. 리소스 ID·공인 IP가 들어 있으니 저장소에 올리지 않는다
- 팀원 여러 명이 바꾸게 되면 S3 백엔드(버킷 버전 관리·암호화, 잠금은 S3 `use_lockfile`)로 옮긴다. 버킷을 만드는 일이라 사용자 승인 뒤에 한다(월 몇 센트)
- 상태 파일을 잃어도 `imports.tf`로 다시 가져올 수 있다

## 바꿀 때

- 예: 서버 크기 `instance_type = "t3.medium"`(`variables.tf` 또는 `-var`), 디스크 늘리기 `root_volume_gb = 30`
- 항상 `terraform plan`을 먼저 보고, **replace(다시 만들기)·destroy가 있으면 멈춘다**
- 서버 크기 변경은 서버가 잠깐 멈췄다 켜진다(공인 IP는 탄력적 IP라 그대로)

## 버전

- Terraform 1.17.2, AWS provider 6.73.0 고정(`.terraform.lock.hcl` 저장소에 포함, linux·windows 해시)
