# ADR-0004: The transcript owns scroll position; cards own none

- Status: accepted
- Date: 2026-11-22
- Scope: mastery study transcript

## Context

After a graded mastery answer the page could jump, lock the wheel at a fixed
`scrollTop`, or hide the newest content above the viewport. Instrumenting
`Element.prototype.scrollTop` showed several writers:

```text
useChatAutoScroll -> 3156 / 4275
MasteryQuestionCard -> 2756
MasteryExplainCard  -> 2756
```

The cards and auto-pin fought each other; an older feedback card could win.

## Decision

One visible rule:

```text
The transcript container owns scroll position.
Cards never call scrollIntoView and never poll scrollTop.
```

On a settled mastery session:

```text
autoFollow = false
```

After messages render, `MasteryStudy` scrolls once to the start of the last
assistant message:

```text
last [data-chat-message-role="assistant"]
-> container.scrollTop = messageTop - 12
```

`overscroll-contain` keeps wheel events inside the transcript. The outer page
is not scrolled.

Pending-question readiness is a separate concern and must not be solved by
scrolling to a card.

## Consequences

- The first screen shows the last generated content, not an old feedback card.
- The wheel is released after the single anchor pass.
- New messages may need the user to scroll; that is preferred to fighting.
- Card-level scroll effects are removed, not merely delayed.

## Alternatives rejected

- More timers: races with late layout and route restoration.
- Sticky cards: covers the explanation/table.
- `scrollIntoView`: scrolls every ancestor, including the outer page.
