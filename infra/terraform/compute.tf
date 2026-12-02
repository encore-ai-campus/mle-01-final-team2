# API 서버(EC2)·탄력적 IP·이미지 저장소(ECR).
# IAM 역할은 사용자가 콘솔에서 관리한다(권한 변경은 사람이 한다). 여기서는 이름으로 읽기만 한다(iam.tf).

resource "aws_instance" "api" {
  ami                    = var.ami_id
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public_2a.id
  vpc_security_group_ids = [aws_security_group.api.id]
  iam_instance_profile   = data.aws_iam_instance_profile.ec2_ssm.name
  ebs_optimized          = false
  monitoring             = false

  credit_specification {
    cpu_credits = "standard" # unlimited면 CPU를 오래 쓰면 추가 요금이 붙는다
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required" # IMDSv2만
    http_put_response_hop_limit = 2          # 컨테이너 안에서 인스턴스 역할(ECR pull)을 쓰려고 2
    instance_metadata_tags      = "disabled"
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = var.root_volume_gb
    iops        = 3000
    throughput  = 125
    encrypted   = true
    kms_key_id  = "arn:aws:kms:ap-northeast-2:346720668840:key/e00f0ec0-697e-44a4-887d-6c0cdaf41433" # 계정 기본 EBS 키(aws/ebs)
    tags        = { Name = "jiwongak-api", Project = "jiwongak" }
  }

  tags = { Name = "jiwongak-api" }

  lifecycle {
    prevent_destroy = true
    # AMI·user_data가 바뀌어도 서버를 새로 만들지 않는다(서버 안 설정은 deploy-aws가 맡는다)
    ignore_changes = [ami, user_data, user_data_base64]
  }
}

resource "aws_eip" "api" {
  domain = "vpc"

  tags = { Name = "jiwongak-api" }

  lifecycle {
    prevent_destroy = true # 공인 IP(52.78.78.0)가 바뀌면 API 주소(api.jiwongak.site A 레코드·sslip.io)·Vercel 설정이 깨진다
  }
}

resource "aws_eip_association" "api" {
  instance_id   = aws_instance.api.id
  allocation_id = aws_eip.api.id
}

resource "aws_ecr_repository" "api" {
  name                 = "jiwongak/api"
  image_tag_mutability = "MUTABLE" # :latest를 덮어쓴다

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_ecr_lifecycle_policy" "api" {
  repository = aws_ecr_repository.api.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "keep last 10 images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 10
      }
      action = { type = "expire" }
    }]
  })
}
