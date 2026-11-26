# ADR 0014: Mastery schema versions use PRAGMA user_version

- Status: accepted
- Date: 2026-11-26
- Scope: mastery SQLite schema and runtime identity

## Context

The mastery store initializes tables with `CREATE TABLE IF NOT EXISTS` and has
no recorded schema version. `PRAGMA user_version` is 0 on every workspace, so
the runtime identity check cannot tell whether a workspace was opened by an
older build.

## Decision

1. `mastery.sqlite3` records its schema generation in `PRAGMA user_version`.
2. Generation 2 is the current floor (the state stored in `state_json` after
   the single-owner and card-contract changes).
3. Schema initialization sets the version only when it is 0; it never lowers a
   higher value.
4. A migration step may raise the version; a lower version than the runtime
   floor is a hard failure in the identity check.
5. `verify_runtime_identity.py` can accept a mastery database path and compare
   `user_version` with the floor.

## Consequences

- A workspace opened by an old build is detectable.
- Rolling back to an older build against a newer workspace fails loudly.
- New schema changes must bump the version and add a migration step.
- The identity script stays read-only; it never writes the version.

## Rejected alternatives

- A metadata table: another table to keep in sync, and `user_version` is the
  SQLite-native place for exactly this.
- Infer the version from columns: ambiguous after every additive change.
- No version: the current state, where identity cannot see schema drift.
