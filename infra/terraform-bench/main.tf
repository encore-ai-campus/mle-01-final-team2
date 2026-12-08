# 임베딩 CPU 측정용 임시 서버(t3.medium). 운영 상태(infra/terraform)와 상태 파일을 나눠, 운영 리소스를 건드리지 않는다.
# 사용자 결정(2026-12-08, 팀 검토 전): Terraform 시험을 겸해 만들고, 측정이 끝나면 terraform destroy로 지운다.
# - 네트워크·서버 역할은 운영 것을 이름으로 읽기만 한다(data). 새로 만드는 것은 보안 그룹과 EC2 하나뿐이다
# - 접속은 SSM만 쓴다. 들어오는 포트는 하나도 열지 않는다
terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.73.0"
    }
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      Project = "jiwongak"
      Purpose = "embed-bench"
    }
  }
}

variable "region" {
  type    = string
  default = "ap-northeast-2"
}

variable "instance_type" {
  type    = string
  default = "t3.medium"
}

variable "ami_id" {
  description = "운영 서버와 같은 Ubuntu 24.04 AMI"
  type        = string
  default     = "ami-080d70bfc072d03f1"
}

data "aws_vpc" "main" {
  tags = { Name = "jiwongak-vpc" }
}

data "aws_subnet" "public_2a" {
  vpc_id = data.aws_vpc.main.id
  tags   = { Name = "jiwongak-public-2a" }
}

data "aws_iam_instance_profile" "ec2_ssm" {
  name = "jiwongak-ec2-ssm"
}

resource "aws_security_group" "bench" {
  name        = "jiwongak-embed-bench"
  description = "embed bench: no inbound, SSM only"
  vpc_id      = data.aws_vpc.main.id

  egress {
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "jiwongak-embed-bench" }
}

resource "aws_instance" "bench" {
  ami                         = var.ami_id
  instance_type               = var.instance_type
  subnet_id                   = data.aws_subnet.public_2a.id
  vpc_security_group_ids      = [aws_security_group.bench.id]
  iam_instance_profile        = data.aws_iam_instance_profile.ec2_ssm.name
  associate_public_ip_address = true # 모델·패키지를 받으려면 밖으로 나가야 한다(들어오는 포트는 없음)

  credit_specification {
    cpu_credits = "standard" # unlimited면 CPU를 오래 쓸 때 추가 요금
  }

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = 30
    encrypted             = true
    delete_on_termination = true
  }

  user_data = <<-EOT
    #!/bin/bash
    apt-get update -qq && apt-get install -y -qq python3-venv python3-pip
  EOT

  tags = { Name = "jiwongak-embed-bench" }
}

output "instance_id" {
  value = aws_instance.bench.id
}
