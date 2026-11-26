# ADR 0014: Mastery schema state is the migration ledger

- Status: accepted
- Date: 2026-11-26
- Scope: mastery SQLite schema and runtime identity

## Context

The mastery store already records applied schema steps in:

```sql
mastery_schema_migrations(name TEXT PRIMARY KEY, applied_at REAL NOT NULL)
```

The current step is `learning_evidence_projection_v1`. There is no separate
`PRAGMA user_version`, and adding one would create a second source of truth.

## Decision

1. `mastery_schema_migrations` is the schema-state source of truth.
2. A workspace is current when it contains every required step name.
3. The required set starts with:

```text
learning_evidence_projection_v1
```

4. New schema changes append a step; they never rewrite history.
5. `verify_runtime_identity.py` accepts a mastery database path and checks the
   required rows read-only. A missing table or step is a hard failure.

## Consequences

- The identity check can see schema drift per workspace.
- Rolling back to a build that does not know a newer step fails loudly.
- No second version counter to keep in sync.

## Rejected alternatives

- `PRAGMA user_version`: a second counter beside the ledger.
- Infer from columns: ambiguous after additive changes.
- No check: the current state, where identity cannot see schema drift.
