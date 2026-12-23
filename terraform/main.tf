terraform {
  required_version = ">= 1.13.0"

  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.102.0"
    }
    hcloud = {
      source  = "hetznercloud/hcloud"
      version = "~> 1.60.1"
    }
  }

  backend "s3" {
    bucket = "niklasea-infrastructure-tofu-state"
    key    = "infrastructure/terraform.tfstate"
    region = "eu-central-003"

    endpoints = {
      s3 = "https://s3.eu-central-003.backblazeb2.com"
    }

    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true

    # B2 rejects atomic lock writes; deployment concurrency prevents competing state writers.
  }

  encryption {
    state {
      enforced = true
    }
    plan {
      enforced = true
    }
  }
}

provider "proxmox" {
  endpoint  = var.proxmox_url
  api_token = var.proxmox_api_token
  insecure  = true

  ssh {
    agent    = true
    username = var.proxmox_username
    password = var.proxmox_password
  }
}

provider "hcloud" {
  token = var.hcloud_token
}
