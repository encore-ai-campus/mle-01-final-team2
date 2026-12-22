# 서버 디스크와 DB 백업 보관 자리. 둘 다 기본은 꺼져 있어(count 0) 켜기 전에는 아무것도 만들지 않는다.
# 켜는 순서·비용은 README "백업". 비용이 생기는 자원이라 사용자 승인 뒤 로컬에서 apply한다.

# ------------------------------------------------------------------ 서버 디스크 스냅샷(DLM)
# 서버에만 있는 것(data/, data/reviews/error_reports.jsonl, .env, Caddy 인증서)을 디스크째 남긴다.
# 역할은 iam.tf와 같은 원칙으로 읽기만 한다. 사용자가 먼저 만든다: aws dlm create-default-role --resource-type snapshot
data "aws_iam_role" "dlm" {
  count = var.enable_ebs_backup ? 1 : 0
  name  = "AWSDataLifecycleManagerDefaultRole"
}

resource "aws_dlm_lifecycle_policy" "api_disk" {
  count              = var.enable_ebs_backup ? 1 : 0
  description        = "jiwongak-api daily root volume snapshot"
  execution_role_arn = data.aws_iam_role.dlm[0].arn
  state              = "ENABLED"

  policy_details {
    resource_types = ["VOLUME"]
    target_tags    = { Name = "jiwongak-api" } # compute.tf root_block_device의 태그

    schedule {
      name      = "daily"
      copy_tags = true

      create_rule {
        interval      = 24
        interval_unit = "HOURS"
        times         = ["19:00"] # UTC. 한국 04:00, 05:30 수집 파이프라인 전
      }

      retain_rule {
        count = var.ebs_backup_keep
      }

      tags_to_add = { SnapshotCreator = "dlm" }
    }
  }
}

# ------------------------------------------------------------------ Supabase 덤프 보관 버킷
# tools/backup_supabase.py가 만든 암호화 파일만 올린다. 개인정보라 보관 기간이 지나면 정말 지워지도록 버전 관리는 켜지 않는다.
resource "aws_s3_bucket" "backup" {
  count         = var.enable_backup_bucket ? 1 : 0
  bucket_prefix = "jiwongak-backup-"

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "backup" {
  count                   = var.enable_backup_bucket ? 1 : 0
  bucket                  = aws_s3_bucket.backup[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "backup" {
  count  = var.enable_backup_bucket ? 1 : 0
  bucket = aws_s3_bucket.backup[0].id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256" # KMS 고객 키는 월 $1이라 쓰지 않는다. 파일은 올리기 전에 이미 암호화돼 있다
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "backup" {
  count  = var.enable_backup_bucket ? 1 : 0
  bucket = aws_s3_bucket.backup[0].id

  rule {
    id     = "expire"
    status = "Enabled"
    filter {}

    expiration {
      days = var.backup_keep_days
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

resource "aws_s3_bucket_policy" "backup" {
  count      = var.enable_backup_bucket ? 1 : 0
  bucket     = aws_s3_bucket.backup[0].id
  depends_on = [aws_s3_bucket_public_access_block.backup]

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "TlsOnly"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.backup[0].arn, "${aws_s3_bucket.backup[0].arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}
