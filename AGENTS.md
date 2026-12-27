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
