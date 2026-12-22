output "api_public_ip" {
  description = "API 서버 공인 IP(탄력적 IP)"
  value       = aws_eip.api.public_ip
}

output "api_domain" {
  description = "API 주소(sslip.io)"
  value       = "${replace(aws_eip.api.public_ip, ".", "-")}.sslip.io"
}

output "instance_id" {
  value = aws_instance.api.id
}

output "ecr_repository_url" {
  value = aws_ecr_repository.api.repository_url
}

output "deploy_role_arn" {
  description = "GitHub Actions 배포 역할(읽기만)"
  value       = data.aws_iam_role.gha_deploy.arn
}

output "backup_bucket" {
  description = "Supabase 덤프 보관 버킷(꺼져 있으면 null)"
  value       = one(aws_s3_bucket.backup[*].bucket)
}
