# Repository agent rules

## Ansible assertions

Ansible roles and playbooks must not add assertions that only check variables
are set/non-empty or match simple formats; tasks consuming the variables will
fail anyway. Assertions are only allowed for invariants the consuming task
cannot detect or where failure would be unsafe or silent.

## Ansible template tasks

Do not split files rendered with `ansible.builtin.template` into separate
tasks just because they need different modes or `no_log`. Render them in one
loop with per-item settings (for example
`no_log: "{{ item.no_log | default(false) }}"`).

## Ansible package installs

Prefer official package repositories over downloaded release artifacts. If a
role must install a binary from a downloaded release artifact instead of the
system package manager, keep the entire installation lifecycle (version check,
staging, download, extraction, binary copy, staging cleanup) in its own tasks
file such as `tasks/install.yml` or `tasks/download.yml`. `tasks/main.yml`
must invoke that file via a single-task `ansible.builtin.import_tasks` or
`ansible.builtin.include_tasks` entry that serves as the role's equivalent of
`ansible.builtin.package`; do not inline download or extraction in `main.yml`.
Keep old installed-version cleanup in a separate cleanup tasks file.
