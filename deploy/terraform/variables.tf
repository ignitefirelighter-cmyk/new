variable "region" {
  description = "AWS region to deploy into."
  type        = string
  default     = "us-east-1"
}

variable "name_prefix" {
  description = "Name tag prefix for resources."
  type        = string
  default     = "equium-miner"
}

variable "architecture" {
  description = "CPU architecture. arm64 = Graviton (cheaper); amd64 = Intel/AMD."
  type        = string
  default     = "arm64"
  validation {
    condition     = contains(["arm64", "amd64"], var.architecture)
    error_message = "architecture must be arm64 or amd64."
  }
}

variable "instance_type" {
  description = "EC2 instance type. Good defaults: t4g.small (cheapest), t4g.medium (recommended), c7g.large (fastest-per-$)."
  type        = string
  default     = "t4g.medium"
}

variable "ssh_public_key" {
  description = "Contents of your SSH public key (e.g. cat ~/.ssh/id_ed25519.pub)."
  type        = string
}

variable "my_ip_cidr" {
  description = "Your public IP in CIDR form, e.g. 203.0.113.7/32. Used to lock down SSH."
  type        = string
}
