variable "region" {
  description = "AWS 리전"
  type        = string
  default     = "ap-northeast-2"
}

variable "instance_type" {
  description = "API 서버 크기. 바꾸면 서버가 잠깐 멈췄다 다시 켜진다(같은 서버 유지)"
  type        = string
  default     = "t3.medium" # 사용자 결정(2026-12-08, 팀 검토 전): 임베딩 CPU 서빙 대비 메모리 3.8GB. 월 약 +$19
}

variable "ami_id" {
  description = "서버를 처음 만들 때 쓴 Ubuntu 24.04 AMI. 기존 서버는 ignore_changes로 바꾸지 않는다"
  type        = string
  default     = "ami-080d70bfc072d03f1"
}

variable "root_volume_gb" {
  description = "루트 디스크(gp3) 크기. 늘리기만 할 수 있다(2026-12-26에 20 → 30)"
  type        = number
  default     = 30
}

variable "enable_ebs_backup" {
  description = "서버 디스크 매일 스냅샷(DLM). 비용이 생기므로 승인 뒤 terraform.tfvars에서 켠다"
  type        = bool
  default     = false
}

variable "ebs_backup_keep" {
  description = "남길 스냅샷 수(하루 1개)"
  type        = number
  default     = 7
}

variable "enable_backup_bucket" {
  description = "암호화한 Supabase 덤프를 둘 비공개 S3 버킷. 승인 뒤 terraform.tfvars에서 켠다"
  type        = bool
  default     = false
}

variable "backup_keep_days" {
  description = "덤프 보관 일수. 지나면 S3가 지운다"
  type        = number
  default     = 14
}
