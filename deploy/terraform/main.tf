// =============================================================================
// Minimal AWS EC2 deployment for the Equium mining bot.
//
// What this provisions:
//   - 1x EC2 instance running Debian 12 (arm64 by default — cheaper + fine
//     for CPU mining on Graviton).
//   - A security group that allows SSH from your IP only.
//   - Cloud-init bootstrap (docker/-compose installed; repo cloned).
//
// What it does NOT do:
//   - It does NOT upload your wallet or .env. You SSH in and create them on
//     the box yourself. The secret key must never transit Terraform state
//     or user-data.
//
// Cost (us-east-1, on-demand, Nov 2025):
//   t4g.small  — $0.0168/hr ≈ $12/month   (2 vCPU, 2 GB — starter)
//   t4g.medium — $0.0336/hr ≈ $24/month   (2 vCPU, 4 GB — recommended)
//   c7g.large  — $0.0725/hr ≈ $52/month   (2 vCPU, 4 GB, Graviton3, faster)
//
// Usage:
//   cd deploy/terraform
//   cp terraform.tfvars.example terraform.tfvars   # edit ssh_public_key, my_ip
//   terraform init
//   terraform apply
//   # then: ssh admin@$(terraform output -raw public_ip)
// =============================================================================

terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.60"
    }
  }
}

provider "aws" {
  region = var.region
}

// Latest Debian 12 AMI for the chosen architecture.
data "aws_ami" "debian" {
  most_recent = true
  owners      = ["136693071363"] // Debian official

  filter {
    name   = "name"
    values = ["debian-12-${var.architecture}-*"]
  }
  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_key_pair" "miner" {
  key_name   = "${var.name_prefix}-key"
  public_key = var.ssh_public_key
}

resource "aws_security_group" "miner" {
  name        = "${var.name_prefix}-sg"
  description = "Equium miner — SSH in, all out"

  ingress {
    description = "SSH from operator"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.my_ip_cidr]
  }

  egress {
    description = "All outbound (RPC, Telegram, Docker Hub)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "${var.name_prefix}-sg" }
}

resource "aws_instance" "miner" {
  ami                    = data.aws_ami.debian.id
  instance_type          = var.instance_type
  key_name               = aws_key_pair.miner.key_name
  vpc_security_group_ids = [aws_security_group.miner.id]

  root_block_device {
    volume_size = 20 // GB — plenty for OS + docker image + logs
    volume_type = "gp3"
    encrypted   = true
  }

  user_data = file("${path.module}/../cloud-init.sh")

  tags = {
    Name    = var.name_prefix
    Project = "equium-miner"
  }
}

output "public_ip" {
  value       = aws_instance.miner.public_ip
  description = "SSH with: ssh admin@<this-ip>"
}

output "instance_id" {
  value = aws_instance.miner.id
}
