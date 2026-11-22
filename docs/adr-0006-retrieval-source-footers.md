# ADR-0006: Source footers are generated from retrieval, never from the model

- Status: accepted
- Date: 2026-11-22
- Scope: mastery teaching cards

## Context

Generated cards cited textbook line numbers that did not support the text:

```text
教材依据：行 3936–4005
```

The cited range was a chapter exercise; the actual EMB passage was around
2110. Some cards wrote "教材依据" themselves, including material the textbook
did not cover ("盲传" procedure), making model additions look sourced.

## Decision

Only `teaching_sources(workspace_root, teaching_text)` may produce a source
footer. It returns the real chunk locator and appends:

```text
以上为检索命中；未列出的行号或教材外程序属于模型补充，需另行核对。
```

`mastery_reteach` no longer accepts a `source_footer` argument.
`mastery_explain` removes model-written line-number citations from final prose
and points to the card footer. `teaching_sources` ranks candidates by distinct
query-term coverage before repeat count, so an exact recipe section is not
outranked by a generic section.

## Consequences

- New cards cite retrieval chunks, not model memory.
- Uncovered content is explicitly a model supplement.
- Old transcript cards are not rewritten; migration would be a separate,
  explicit operation.
- Chunk locators can still be broader than a single line (for example Ashby
  around line 2847 inside 2836–2851); this is a precision limitation, not
  fabricated provenance.

## Alternatives rejected

- Trust model-written footers: produced verifiably wrong citations.
- Strip all citations: loses useful traceability.
- Rewrite old messages: mixes generated history with a new provenance pass.
