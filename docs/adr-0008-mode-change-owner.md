# ADR 0008: mode changes have one owner

## Context

`review → study` was implemented twice:

```text
PUT /topics/{path}/sessions/{id}/mode
mastery_mode tool
```

Each did its own transition detection, abandoned the old review card, wrote
`mastery_session_mode`, and wrote `mastery_review_handoff`. The two copies drifted:
the API path once cleared the card but forgot the handoff; the tool path once used
`service` before it existed.

## Decision

`capabilities/mastery/binding.py::change_mode` owns the transition.

```python
async def change_mode(session_id, path_id, requested, store) -> bool:
    # returns True when this was review -> study
```

It:

1. reads the previous mode from session preferences;
2. abandons the active interaction on review → study;
3. persists `mastery_session_mode`;
4. persists `mastery_review_handoff` through the owner from ADR 0007.

The API and the `mastery_mode` tool only call this function. They may still set
same-turn loop flags, but they do not write either preference directly.

## Consequences

- One transition table, one place to fix.
- API and tool cannot disagree about whether handoff started.
- A new mode pair (for example outline → review) is added in one function.
- `binding.py` becomes the mode/handoff seam; keep it small.

## Alternatives rejected

- Share a helper that only writes preferences: the card cleanup would still be duplicated.
- Move transition logic into the router: the tool cannot call a router.
- Move it into `tools.py`: the API would import a tool module for state.
