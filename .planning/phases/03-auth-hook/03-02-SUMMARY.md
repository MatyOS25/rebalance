---
phase: 03-auth-hook
plan: 02
subsystem: infra
tags: [freeradius, rlm_python, vlan, radius, bash, radtest, mikrotik, deploy]

# Dependency graph
requires:
  - phase: 03-auth-hook/03-01
    provides: src/hook/vlan_balancer.py rlm_python module with instantiate/post_auth/detach functions
provides:
  - freeradius/mods-available/python-rebalancer — rlm_python module config wiring vlan_balancer into FreeRADIUS 3.x
  - freeradius/sites-available/rebalancer-post-auth — post-auth section placement guide with EAP and warning notes
  - scripts/install.sh — deployment script symlinking FR config and enabling module
  - tests/test_hook_integration.sh — radtest integration test verifying VLAN attributes
affects: [04-deployment, freeradius-config, production-deploy]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - FreeRADIUS mods-available/mods-enabled symlink pattern for module enabling (never copy files)
    - rlm_python config with dual python_path (project root + venv site-packages) for src.* and PyPI imports
    - Deployment script with preflight checks, symlinks, vendor dict warning, manual restart instruction
    - radtest integration test pattern with attribute presence checks and optional vendor-attribute warning

key-files:
  created:
    - freeradius/mods-available/python-rebalancer
    - freeradius/sites-available/rebalancer-post-auth
    - scripts/install.sh
    - tests/test_hook_integration.sh
  modified: []

key-decisions:
  - "python_path includes both /opt/radius-rebalancer (project root for src.* imports) and venv/lib/python3.11/site-packages (PyPI deps) separated by colon — both paths mandatory"
  - "install.sh does NOT auto-restart FreeRADIUS — prints manual restart command instead; safer for production environments"
  - "sites-available/rebalancer-post-auth is documentation only (not symlinked) — prevents accidental site replacement"
  - "Mikrotik vendor dictionary check is a warning not an error in install.sh — deployment continues but operator is informed"
  - "Integration test treats Mikrotik-Rate-Limit as optional warning (not failure) — absent vendor dict is a config issue not a hook failure"

patterns-established:
  - "Pattern 4 (FR deploy): ln -sf from PROJ_DIR to FR_DIR/mods-available then ln -sf mods-available to mods-enabled — standard FreeRADIUS 3.x module enable pattern"
  - "Pattern 5 (integration test): capture radtest stdout; check exit code first; check Access-Accept; check mandatory VLAN attrs; warn on optional vendor attrs — graduated assertion severity"

requirements-completed: [HOOK-01, HOOK-02]

# Metrics
duration: 2min
completed: 2026-02-25
---

# Phase 3 Plan 02: Auth Hook Config and Deployment Summary

**FreeRADIUS rlm_python module config, post-auth placement guide, symlink-based install script, and radtest integration test wiring vlan_balancer.py into a running FreeRADIUS 3.x instance**

## Performance

- **Duration:** ~2 min
- **Started:** 2026-02-25T19:21:44Z
- **Completed:** 2026-02-25T19:23:43Z
- **Tasks:** 2
- **Files modified:** 4 (all created)

## Accomplishments

- FreeRADIUS module config (`freeradius/mods-available/python-rebalancer`) with correct `module = vlan_balancer`, dual `python_path` for project root and venv site-packages, and all three `func_*` directives (`func_instantiate`, `func_post_auth`, `func_detach`)
- Post-auth placement guide documenting exactly where to add `python-rebalancer` in the default site, with EAP inner-tunnel note and a clear warning against `authorize` section placement
- `scripts/install.sh` deployment script with preflight checks, two-step symlink setup (mods-available then mods-enabled), Mikrotik vendor dictionary check, and manual restart instruction
- `tests/test_hook_integration.sh` radtest integration test verifying Access-Accept, Tunnel-Type, Tunnel-Medium-Type, Tunnel-Private-Group-Id with graduated severity (FAIL on missing VLAN attrs, WARNING on missing Mikrotik-Rate-Limit)

## Task Commits

Each task was committed atomically:

1. **Task 1: Create FreeRADIUS module config and site config snippet** - `7dd9c43` (feat)
2. **Task 2: Create install.sh deployment script and integration test** - `2edcd3e` (feat)

**Plan metadata:** (docs commit below)

## Files Created/Modified

- `freeradius/mods-available/python-rebalancer` — rlm_python module config for FreeRADIUS 3.x; resolves `module = vlan_balancer` to `src/hook/vlan_balancer.py` via python_path
- `freeradius/sites-available/rebalancer-post-auth` — documentation-only snippet: where to add the hook in post-auth, EAP note, authorize-section warning
- `scripts/install.sh` — root-run deployment script; symlinks module config, enables it, checks Mikrotik dict, prints next steps
- `tests/test_hook_integration.sh` — bash integration test using radtest; verifies 4 attributes with graduated pass/warn/fail logic

## Decisions Made

- **python_path dual entries required:** The hook imports both `from src.config.loader import load_config` (needs project root) and `import sqlalchemy` (needs venv site-packages). Both paths separated by `:` are mandatory in the `python_path` directive.
- **No auto-restart in install.sh:** FreeRADIUS restart in production requires human judgment. Script prints the command but does not execute it, preventing accidental service interruption.
- **sites-available file is documentation only:** Making it a plain comment file rather than a real virtual server config prevents `install.sh` from accidentally replacing the operator's existing default site configuration.
- **Mikrotik dict check is warning not blocking:** Dictionary absence prevents rate-limit attributes but does not break VLAN assignment. Deployment should not fail on a missing optional feature.
- **Integration test Mikrotik check is WARNING not FAIL:** Same reasoning — the test validates the hook's core function (VLAN assignment) not the FR vendor dictionary configuration.

## Deviations from Plan

None — plan executed exactly as written.

## Issues Encountered

None.

## User Setup Required

None — no external service configuration required at this stage. The install.sh script handles all FreeRADIUS configuration when run as root on the target server.

## Next Phase Readiness

- All FreeRADIUS configuration artifacts are ready for deployment
- Phase 4 (deployment) can proceed with: `sudo bash scripts/install.sh` followed by manual post-auth section edit and `systemctl restart freeradius`
- Pre-Phase-3 blockers still apply before production deployment:
  - FreeRADIUS version on target server must be confirmed (3.x vs 4.x)
  - Authentication type (MAC/WPA2-Personal vs EAP) must be confirmed for correct post-auth placement
  - Python version in the venv path (`python3.11`) must match the server's Python interpreter

## Self-Check: PASSED

**Files verified:**
- FOUND: freeradius/mods-available/python-rebalancer
- FOUND: freeradius/sites-available/rebalancer-post-auth
- FOUND: scripts/install.sh
- FOUND: tests/test_hook_integration.sh

**Commits verified:**
- FOUND: 7dd9c43 feat(03-02): create FreeRADIUS module config and site config snippet
- FOUND: 2edcd3e feat(03-02): create install.sh deployment script and integration test

---
*Phase: 03-auth-hook*
*Completed: 2026-02-25*
