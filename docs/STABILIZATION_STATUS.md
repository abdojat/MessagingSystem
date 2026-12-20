# Stabilization Status

Last updated: 2026-08-11

## Purpose

This is the current technical validation summary for the final cleaned repository. Historical Phase 1-12 chronology and historical test counts are preserved unchanged under [`reports/security/`](../reports/security/README.md).

## Final-cleanup validation

Fresh validation from this handoff pass is mirrored in [`FINAL_REPOSITORY_HANDOFF.md`](../FINAL_REPOSITORY_HANDOFF.md).

| Check | Current result |
|---|---|
| Full backend suite | Passed: 353 tests; 2 upstream passlib/Argon2 warnings |
| Focused post-Phase-7 and Phase 8-11 regressions | Passed: 134 tests; 2 upstream passlib/Argon2 warnings |
| Frontend `npm ci` | Passed from the lockfile |
| Frontend typecheck/build | Passed; Next.js reported only its middleware-convention deprecation warning |
| Python compile/worker validation | `compileall` passed; the worker image built from the production Compose graph |
| Backend/worker/production Compose builds | Passed: backend, worker, frontend, and migrate images built |
| Development/hardened/production Compose renders | All three passed |
| Nginx syntax | Hardened and production configurations passed `nginx -t` |
| Alembic single head and fresh migration | Passed at `0024_phase11_merkle_audit`; an empty database contained zero synthetic checkpoint batches |
| Retained-volume migration | Passed from `0016_backfill_owner_memberships` through `0024_phase11_merkle_audit`; the Phase 3 attachment backfill safely skipped JSON `null`/non-array legacy values, and its isolated PostgreSQL regression passed |
| Retained RabbitMQ topology | Three current legacy unbounded user queues were narrowly migrated to bounded arguments; audited replay left all 18 desired binding generations reconciled and no failed/pending outbox rows |
| Backup/restore drill | Repeatable isolated PostgreSQL + upload restore check added; see the [drill](TESTING.md#disposable-backuprestore-drill) for scope and GitHub Actions for run evidence. |
| Safe release verifier | Passed, including 353 backend tests, frontend checks, locale parity, Compose renders, and hardened Nginx syntax |
| Data-creating release-candidate verifier | Passed core identity, RBAC, delivery, encryption, upload, sync, presence, session, audit, and removal checks; external SMTP transport was not exercised |
| Merkle demo and operator CLI | Passed hashes, inclusion proof, Ed25519 signature, checkpoint chain, expected tamper rejection, status/verify/proof, and online/offline anchor verification |
| Markdown links, secret/artifact scan, `git diff --check` | Passed |

## Release identity

- Branch: `master`
- Phase 11 baseline: `9dfc35ba710d5ca2a34c71ed0c1a61e5e2c4dfd0`
- Phase 12 release-candidate commit: `2365659559d5791e0e2899bf4b6a04f111290fac`
- Alembic head: `0024_phase11_merkle_audit`

## Scope statement

This cleanup does not introduce a Phase 13, a new hardening program, or an architectural redesign. It organizes historical evidence, removes confirmed dead/template files and dependencies, consolidates current documentation, and revalidates the existing release candidate.
