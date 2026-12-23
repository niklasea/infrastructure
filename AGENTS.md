# Repository agent rules

## Ansible assertions

Ansible roles and playbooks must not add assertions that only check variables
are set/non-empty or match simple formats; tasks consuming the variables will
fail anyway. Assertions are only allowed for invariants the consuming task
cannot detect or where failure would be unsafe or silent.
