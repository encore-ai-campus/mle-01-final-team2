# IAM은 읽기만 한다. 역할·정책 변경은 사용자가 콘솔에서 하고(정책 원본은 deploy/aws/iam/), 여기서는 참조만 한다.

data "aws_iam_instance_profile" "ec2_ssm" {
  name = "jiwongak-ec2-ssm"
}

data "aws_iam_role" "gha_deploy" {
  name = "jiwongak-gha-deploy"
}

data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}
