# AWS 인프라 테라폼

2026-11-30에 손으로(AWS 커넥터) 만든 서울 리전 리소스를 **새로 만들지 않고 import로 가져와** 코드로 관리한다. 사용자 결정(2026-12-01, 팀 검토 전).

## 무엇을 관리하나

| 파일 | 리소스 | 비고 |
|---|---|---|
| `network.tf` | VPC `jiwongak-vpc`, 서브넷 `jiwongak-public-2a`, 인터넷 게이트웨이, 라우팅 표·연결, 보안 그룹 `jiwongak-api`(80·443만) | VPC 기본 보안 그룹·기본 라우팅 표는 관리하지 않는다 |
| `compute.tf` | EC2 `jiwongak-api`(t3.small, gp3 20GB 암호화, IMDSv2), 탄력적 IP `52.78.78.0`·연결, ECR `jiwongak/api`·수명 주기(최근 10개) | EC2·탄력적 IP·ECR은 `prevent_destroy`. EC2는 AMI·user_data가 바뀌어도 다시 만들지 않는다 |
| `iam.tf` | 서버 역할 `jiwongak-ec2-ssm`, 배포 역할 `jiwongak-gha-deploy`, GitHub OIDC 공급자 | **읽기만**. 권한 변경은 사용자가 콘솔에서 한다(정책 원본 `deploy/aws/iam/`) |
| `backup.tf` | 서버 디스크 매일 스냅샷(DLM), Supabase 덤프 보관 버킷(S3) | **기본 꺼짐**. 아래 "백업" |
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

## 백업(기본 꺼짐, 승인 뒤 켠다)

`backup.tf`는 변수가 `false`인 동안 아무것도 만들지 않는다. 그래서 GitHub의 plan 검사도 그대로 `0 to add`다. 절차 전체는 `docs/guides/RUNBOOK_장애복구_플랜B_v0.1.md` 6절.

| 방법 | 되살리는 것 | 월 비용(서울, 2026-12-22 AWS 공개 가격표) | 판단 |
|---|---|---|---|
| EBS 스냅샷(DLM) 매일·7개 | 디스크 전체(`data/`·신고 기록·`.env`·Docker·Caddy) | $0.05/GB·월. 첫 스냅샷 최대 20GB $1.00 + 바뀐 블록(하루 2GB로 **가정**하면 7일 14GB $0.70) = **최대 약 $1.7** | **제안** |
| 비공개 S3에 파일 복사 | 고른 폴더만. 서버는 새로 깔아야 한다 | $0.025/GB·월. 3GB 7벌이면 약 $0.53 | 싸지만 서버 역할에 쓰기 권한을 더하고 복사 스크립트를 관리해야 한다 |
| 비공개 S3(Supabase 덤프용) | 암호화한 DB 덤프 | 덤프가 100MB라고 **가정**하고 14벌이면 약 $0.04 | **제안**(덤프 보관 전용) |

1. 사용자가 DLM 역할을 만든다(IAM은 사람이 바꾼다): `aws dlm create-default-role --resource-type snapshot`
2. 콘솔에서 서버 볼륨의 태그가 `Name=jiwongak-api`인지 본다. 스냅샷 정책은 이 태그로 볼륨을 찾는다
3. 상태 파일이 있는 PC의 `infra/terraform/terraform.tfvars`(git 제외)에 `enable_ebs_backup = true`, `enable_backup_bucket = true`
4. `terraform plan`이 **추가 6개(DLM 1, S3 5)·변경 0·삭제 0**인지 보고 `terraform apply`
5. 다음 날 콘솔 EC2 → Snapshots에 `SnapshotCreator=dlm` 스냅샷이 있는지 본다

- 스냅샷에는 `.env`가 들어 있다. 공유(다른 계정·공개)하지 않는다
- 끄기: `enable_ebs_backup = false` 뒤 apply. **이미 만든 스냅샷은 남으니** 콘솔에서 지운다. 버킷은 `prevent_destroy`라 비운 뒤 그 줄을 지워야 없앨 수 있다

## 바꿀 때

- 예: 서버 크기 `instance_type = "t3.medium"`(`variables.tf` 또는 `-var`), 디스크 늘리기 `root_volume_gb = 30`
- 항상 `terraform plan`을 먼저 보고, **replace(다시 만들기)·destroy가 있으면 멈춘다**
- 서버 크기 변경은 서버가 잠깐 멈췄다 켜진다(공인 IP는 탄력적 IP라 그대로)

## 버전

- Terraform 1.17.2, AWS provider 6.73.0 고정(`.terraform.lock.hcl` 저장소에 포함, linux·windows 해시)
