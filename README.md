# Infrastructure

## Provisioning

Provisioning uses OpenTofu with an S3 state backend to avoid vendor lock-in and keep flexibility if a storage provider is unavailable.

### State backend

State uses the Backblaze B2 bucket and key configured in `terraform/main.tf`. The S3 region and endpoint must match the bucket's Backblaze B2 region. Bucket versioning keeps prior state versions for recovery; Object Lock stays disabled so OpenTofu can update state.

B2 does not support native state locking. A workflow concurrency group serializes CI runs, and manual state operations do not overlap deployments.

OpenTofu encrypts state and plan files with a passphrase supplied through the deployment environment; losing access to it makes the state unrecoverable. Encryption is enforced, so OpenTofu refuses to read or write unencrypted state or plans.

### Restoring state

Copy a prior object version to an isolated S3-compatible backend and verify it with `tofu plan`, without overwriting the live state key. `tofu state pull` produces plaintext secrets, so its output is unsafe to commit or store unprotected.

### GitHub Actions configuration

The deployment workflow runs in a GitHub environment: credentials and internal address and domain inputs are environment secrets, while the server and VM definitions and Proxmox username remain repository variables. The runner needs outbound B2 access and the SSH access the Proxmox provider requires.

## Server configuration

After provisioning infrastructure, the rest of the configuration is done through Ansible.

### Ansible inventory

Ansible is configured to automatically detect hosts using dynamic inventory. This way, I do not need to produce and send host details from OpenTofu to Ansible.

I am using separate read-only API tokens for the dynamic inventory that are encrypted using `ansible-vault encrypt_string -n <variable_name> '<secret>'` because the dynamic inventory does not make use of the regular vault(s) under `group_vars`.

To see the inventory, install the inventory plugins with `ansible-galaxy install -r requirements.yml` and run `ansible-inventory --graph --ask-vault-pass`.

### Backups

Application data is backed up with restic to an append-only repository on the
`backup01` VM, stored on the TrueNAS dataset `backup/restic`. See
[`ansible/backup-runbook.md`](ansible/backup-runbook.md) for the architecture,
required vault values, restore procedures and migration notes.

### Bootstrapping the CI/CD environment

Since I am deploying to my own hardware, I need some way to connect the CI/CD pipeline to my local hypervisor. I do so by setting up a VM on the local network running a GitHub Actions runner. Since this server otherwise does not need ongoing management, I simply create it through Ansible and run the playbook ad hoc:

`ansible-playbook infrastructure_bootstrap.yml --ask-vault-pass`
