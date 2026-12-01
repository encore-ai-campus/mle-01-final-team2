# 지원각 AWS 인프라(서울). 2026-11-30에 손으로 만든 리소스를 import로 가져와 관리한다.
# 사용자 결정(2026-12-01, 팀 검토 전). 순서·주의는 README.md.
terraform {
  required_version = ">= 1.5.0" # import 블록

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.73.0" # 고정. 올릴 때는 terraform init -upgrade 뒤 plan이 0 change인지 본다
    }
  }

  # 상태 파일은 지금 로컬(git 제외)이다. 팀이 같이 쓰게 되면 S3 백엔드로 옮긴다(README "상태 파일").
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project = "jiwongak"
    }
  }
}
