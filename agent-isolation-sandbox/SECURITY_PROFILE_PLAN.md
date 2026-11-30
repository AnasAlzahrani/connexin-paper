# Security Profile Plan

## 1. Purpose

Phase 1, Phase 2, and Phase 3 hardening reduce container privilege, resource abuse, and filesystem mutation risk. The remaining hardening gap is host-enforced security policy: syscall filtering through seccomp and Linux security module policy through AppArmor.

Seccomp and AppArmor matter because non-root users, dropped capabilities, resource limits, and read-only filesystems do not fully constrain the kernel interface available to a container. Security profiles can reduce the syscall and host interaction surface, but they are host-dependent and can break Python/Uvicorn workloads if applied too aggressively.

## 2. Current Baseline

Current hardening baseline:

- services run as non-root users
- `cap_drop: ALL` is enabled
- `no-new-privileges` is enabled
- memory limits are enabled
- CPU limits are enabled
- PID/process limits are enabled
- root filesystems are read-only
- `/tmp` is mounted as tmpfs for all services
- `message_bus` keeps explicit writable `/app/logs` for ledger persistence
- verifier result is `overall PASS`

## 3. Seccomp Plan

Current Docker default seccomp behavior should be treated as the baseline.

Phase 4A does not create or apply a custom seccomp profile.

Future seccomp work should:

- verify whether a seccomp profile is active where the host supports inspection
- document whether the active profile is Docker default or custom
- keep Docker default seccomp as the first compatibility baseline
- require separate approval before adding a custom profile
- require syscall compatibility testing before restricting Python/Uvicorn further

Custom seccomp profiles should not be introduced until the project has a verifier that can detect profile status and confirm all existing service and isolation tests still pass.

## 4. AppArmor Plan

AppArmor is host-dependent. Some hosts may use Docker's default AppArmor profile, some may not have AppArmor enabled, and some environments may use a different Linux security module.

Phase 4A does not create or apply a custom AppArmor profile.

Future AppArmor work should:

- detect whether AppArmor is available on the host
- detect whether Docker's default AppArmor profile is active where supported
- avoid assuming AppArmor exists in every runtime environment
- require separate approval before adding custom profiles
- treat `message_bus` separately because it must write to `/app/logs`

Custom AppArmor profiles should be tested incrementally, starting with the stateless services before tightening `message_bus`.

## 5. Verification Plan

A future hardening verifier should check:

- services still start
- seccomp profile status is detected where the host supports it
- AppArmor profile status is detected where the host supports it
- no service runs in privileged mode
- Phase 1 hardening remains active
- Phase 2 hardening remains active
- Phase 3 hardening remains active
- `verifier/run_all.py` still returns `overall PASS`

Profile detection should report unsupported host features clearly instead of treating host incompatibility as proof of failure.

## 6. Risks

Risks:

- host incompatibility
- breaking Python/Uvicorn syscalls
- breaking `message_bus` ledger writes
- false confidence from profile names without real tests
- applying custom profiles before compatibility is known
- weakening existing Phase 1/2/3 hardening to make profiles work

## 7. Decision

Phase 4A is design-only.

No seccomp or AppArmor implementation has been added.

Implementation requires separate approval.
