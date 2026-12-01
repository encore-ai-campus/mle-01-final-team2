# 2026-11-30에 AWS 커넥터로 만든 리소스를 상태로 가져온다(새로 만들지 않는다).
# 처음 plan 결과가 "N to import, 0 to add, 0 to change, 0 to destroy"여야 한다. 아니면 apply하지 말고 .tf를 고친다.
# 한 번 apply로 가져온 뒤에는 이 블록이 있어도 아무 일도 하지 않는다.

import {
  to = aws_vpc.main
  id = "vpc-09037617812052e59"
}

import {
  to = aws_subnet.public_2a
  id = "subnet-0c3bde958dd631c26"
}

import {
  to = aws_internet_gateway.main
  id = "igw-0aa37de6b74621059"
}

import {
  to = aws_route_table.public
  id = "rtb-09b248b22498c6dd1"
}

import {
  to = aws_route_table_association.public_2a
  id = "subnet-0c3bde958dd631c26/rtb-09b248b22498c6dd1"
}

import {
  to = aws_security_group.api
  id = "sg-0bcbef607590ad2ac"
}

import {
  to = aws_instance.api
  id = "i-037833ed9f607411c"
}

import {
  to = aws_eip.api
  id = "eipalloc-08476237adc0235b2"
}

import {
  to = aws_eip_association.api
  id = "eipassoc-0bd903754ec4dd905"
}

import {
  to = aws_ecr_repository.api
  id = "jiwongak/api"
}

import {
  to = aws_ecr_lifecycle_policy.api
  id = "jiwongak/api"
}
