# 네트워크: VPC 1개, 공개 서브넷 1개(2a), 인터넷 게이트웨이, 라우팅 표.
# VPC 기본 보안 그룹·기본 라우팅 표는 관리하지 않는다(AWS가 만든 것 그대로).

resource "aws_vpc" "main" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = "jiwongak-vpc" }
}

resource "aws_subnet" "public_2a" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.20.1.0/24"
  availability_zone       = "${var.region}a"
  map_public_ip_on_launch = false # 공인 IP는 탄력적 IP로 붙인다

  tags = { Name = "jiwongak-public-2a" }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = { Name = "jiwongak-igw" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = { Name = "jiwongak-public-rt" }
}

resource "aws_route_table_association" "public_2a" {
  subnet_id      = aws_subnet.public_2a.id
  route_table_id = aws_route_table.public.id
}

# 80·443만 연다. 22번(SSH)은 열지 않는다(접속은 SSM Session Manager).
resource "aws_security_group" "api" {
  name        = "jiwongak-api"
  description = "jiwongak API: HTTP/HTTPS only, no SSH (use SSM)"
  vpc_id      = aws_vpc.main.id

  ingress {
    description = "HTTP (Caddy ACME/redirect)"
    protocol    = "tcp"
    from_port   = 80
    to_port     = 80
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "HTTPS"
    protocol    = "tcp"
    from_port   = 443
    to_port     = 443
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "jiwongak-api" }
}
