# Backend de Pulso para el taller: un EC2 pequeño con Docker Compose (API + Postgres)
# y CloudFront delante para tener HTTPS sin comprar dominio.
#
#   navegador ──HTTPS──► CloudFront ──HTTP:80──► EC2 (solo acepta tráfico de CloudFront)
#
# Estado local (terraform.tfstate en esta carpeta, fuera de git): es un servicio de un día.

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      Proyecto      = "pulso-taller"
      GestionadoPor = "terraform"
    }
  }
}

data "aws_vpc" "por_defecto" {
  default = true
}

data "aws_subnets" "por_defecto" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.por_defecto.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

# Solo CloudFront puede llegar al puerto 80: nadie entra directo a la máquina.
data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

resource "random_password" "postgres" {
  length  = 32
  special = false
}

resource "random_password" "admin" {
  length  = 24
  special = false
}

resource "aws_security_group" "servidor" {
  name_prefix = "pulso-taller-"
  description = "Pulso: HTTP solo desde CloudFront"
  vpc_id      = data.aws_vpc.por_defecto.id

  ingress {
    description     = "HTTP desde CloudFront"
    from_port       = 80
    to_port         = 80
    protocol        = "tcp"
    prefix_list_ids = [data.aws_ec2_managed_prefix_list.cloudfront.id]
  }

  egress {
    description = "Salida: paquetes, imagen de GHCR y SSM"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  lifecycle {
    create_before_destroy = true
  }
}

data "aws_iam_policy_document" "confianza_ec2" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "servidor" {
  name               = "pulso-taller-servidor"
  assume_role_policy = data.aws_iam_policy_document.confianza_ec2.json
}

# Administración por SSM (Session Manager / Run Command): sin SSH ni llaves.
resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.servidor.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "servidor" {
  name = aws_iam_role.servidor.name
  role = aws_iam_role.servidor.name
}

resource "aws_instance" "servidor" {
  ami                    = data.aws_ssm_parameter.al2023.value
  instance_type          = var.tipo_instancia
  subnet_id              = sort(data.aws_subnets.por_defecto.ids)[0]
  vpc_security_group_ids = [aws_security_group.servidor.id]
  iam_instance_profile   = aws_iam_instance_profile.servidor.name

  user_data = templatefile("${path.module}/arranque.sh.tftpl", {
    imagen            = var.imagen
    clave_postgres    = random_password.postgres.result
    clave_admin       = random_password.admin.result
    limite_por_minuto = var.limite_por_minuto
  })
  user_data_replace_on_change = true

  metadata_options {
    http_tokens = "required"
  }

  root_block_device {
    volume_size = 8
    volume_type = "gp3"
    encrypted   = true
  }

  tags = {
    Name = "pulso-taller"
  }
}

# IP fija: si la máquina se reinicia, CloudFront sigue encontrando su origen.
resource "aws_eip" "servidor" {
  instance = aws_instance.servidor.id
  domain   = "vpc"
}

resource "aws_cloudfront_distribution" "api" {
  enabled         = true
  comment         = "Pulso: backend del taller"
  price_class     = "PriceClass_100"
  is_ipv6_enabled = true

  origin {
    origin_id   = "ec2"
    domain_name = aws_eip.servidor.public_dns
    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "http-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }

  default_cache_behavior {
    target_origin_id       = "ec2"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods         = ["GET", "HEAD"]
    # Sin caché (es una API en vivo) y reenviando Origin, cuerpo y cabeceras al backend.
    cache_policy_id          = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" # Managed-CachingDisabled
    origin_request_policy_id = "b689b0a8-53d0-40ab-baf2-68738e2966ac" # Managed-AllViewerExceptHostHeader
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }
}
