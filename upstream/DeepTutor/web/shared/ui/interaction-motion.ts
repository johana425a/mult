/**
 * One owner for the motion of things that appear and disappear (ADR 0031).
 *
 * A component marks an element it mounts conditionally with `data-anim`. This
 * module watches the document, plays the entry when React inserts the element,
 * and plays the exit by putting the element React just removed back in place,
 * inert, until its exit has finished. Components keep plain `open && <Menu/>`.
 *
 *   pop      menus and popovers; grow from the point that was pressed
 *   overlay  full-screen scrims; the scrim fades, the panel inside grows
 *   fold     in-flow sections and list rows; their height opens and closes
 *   toast    a fold that also slides in from below
 *   view     a panel that replaces another one; entry only
 *   flip     the other face of a card, turning into view; entry only
 *   drawer   side panels; slide a short way from their edge
 *
 * Children of a `data-reorder` list glide to their new places when a control in
 * the page changes their order.
 *
 * Only the element at the root of an insertion moves, so a page that mounts
 * with a section already open draws the finished state. Nothing moves before
 * the first press or key, or under reduced motion.
 */
export type InteractionMotion = "pop" | "overlay" | "fold" | "toast" | "view" | "flip" | "drawer";

const EASE = "cubic-bezier(0.32, 0.72, 0, 1)";
const SPRING = "cubic-bezier(0.34, 1.36, 0.64, 1)";
/** More rows than this in one step fade in one after another, or just change. */
const MAX_FOLDS_PER_STEP = 3;
/** A longer batch is a list loading, not something the person asked to see. */
const MAX_CASCADE = 24;
const CASCADE_STEP = 18;
/** Taller sections fade: animating their height re-lays out too much. */
const MAX_FOLD_VIEWPORTS = 1.5;
/** ADR-0004: heights inside the transcript never animate. */
const TRANSCRIPT = "[data-chat-message-role]";
const CONTROL = "button, summary, a, [role=button], [role=menuitem], [role=option], [role=tab]";
const CHEVRON_ANGLE: Record<string, number> = { right: 0, down: 90, left: 180, up: 270 };

type Leaving = { parent: Node; element: HTMLElement; remove: () => void };

function kindOf(node: Node): InteractionMotion | null {
  return node instanceof HTMLElement ? ((node.dataset.anim as InteractionMotion) ?? null) : null;
}

/** Rotation that turns the old chevron's direction into the new one's. */
export function chevronTurn(from: Element, to: Element): number | null {
  const angle = (icon: Element) => {
    const name = /lucide-chevron-(right|down|left|up)\b/.exec(icon.getAttribute("class") ?? "")?.[1];
    return name ? CHEVRON_ANGLE[name] : null;
  };
  const before = angle(from);
  const after = angle(to);
  if (before === null || after === null) return null;
  return ((before - after + 540) % 360) - 180;
}

export function startInteractionMotion(doc: Document = document): () => void {
  const view = doc.defaultView;
  // Without the Web Animations API elements simply appear and disappear.
  if (!view || typeof view.HTMLElement.prototype.animate !== "function") return () => {};
  const reduced = view.matchMedia("(prefers-reduced-motion: reduce)");
  const scrolls = new WeakMap<Element, number>();
  const leaving = new Set<Leaving>();
  const origins = new WeakMap<Element, string>();
  /** Where the children of each reorderable list stood at the last press. */
  const places = new WeakMap<Node, Map<Element, number>>();
  let armed = false;
  let origin: { x: number; y: number } | null = null;

  const onPointer = (event: PointerEvent) => {
    armed = true;
    origin = { x: event.clientX, y: event.clientY };
  };
  const onKey = () => {
    armed = true;
    origin = null;
  };
  const placesIn = (list: Element) => {
    const top = list.getBoundingClientRect().top;
    return new Map([...list.children].map((child) => [child, child.getBoundingClientRect().top - top] as const));
  };
  const onPress = () => {
    for (const list of doc.querySelectorAll("[data-reorder]")) places.set(list, placesIn(list));
  };
  const reorder = (list: Element) => {
    const before = places.get(list);
    if (!before) return;
    const after = placesIn(list);
    places.set(list, after);
    for (const [child, top] of after) {
      const shift = (before.get(child) ?? top) - top;
      if (Math.abs(shift) < 1) continue;
      child.animate([{ translate: `0 ${shift}px` }, { translate: "0 0" }], { duration: 280, easing: EASE });
    }
  };
  // A removed element forgets its scroll offset, so a scrolled menu would
  // jump to its top while closing.
  const onScroll = (event: Event) => {
    const target = event.target;
    if (target instanceof Element && target.closest("[data-anim]")) scrolls.set(target, target.scrollTop);
  };

  /** The pressed point (or focused control) in the element's own box. */
  const originWithin = (element: HTMLElement): string => {
    const rect = element.getBoundingClientRect();
    let point = origin;
    if (!point) {
      const focused = doc.activeElement;
      if (!focused || focused === doc.body || element.contains(focused)) return "50% 0%";
      const box = focused.getBoundingClientRect();
      point = {
        x: Math.min(Math.max(rect.left + rect.width / 2, box.left), box.right),
        y: Math.min(Math.max(rect.top + rect.height / 2, box.top), box.bottom),
      };
    }
    // Menus that open upward shift themselves with a transform; the origin is
    // measured from the box before that shift.
    const { transform } = view.getComputedStyle(element);
    const shift = transform && transform !== "none" ? new DOMMatrix(transform) : null;
    const clamp = (value: number, size: number) => Math.min(Math.max(value, 0), size);
    const x = clamp(point.x - rect.left, rect.width) + (shift?.m41 ?? 0);
    const y = clamp(point.y - rect.top, rect.height) + (shift?.m42 ?? 0);
    return `${x}px ${y}px`;
  };

  const panelOf = (overlay: HTMLElement) =>
    [...overlay.children].reverse().find((child): child is HTMLElement => child instanceof HTMLElement) ?? null;

  const foldFrames = (element: HTMLElement, from: number): [Keyframe, Keyframe] | null => {
    const height = element.offsetHeight;
    if (
      element instanceof HTMLTableRowElement ||
      height > view.innerHeight * MAX_FOLD_VIEWPORTS ||
      element.closest(TRANSCRIPT)
    ) {
      return null;
    }
    const style = view.getComputedStyle(element);
    const parent = element.parentElement ? view.getComputedStyle(element.parentElement) : null;
    const stacked = parent && (parent.display.includes("grid") || parent.flexDirection.startsWith("column"));
    const gap = parent && stacked && /flex|grid/.test(parent.display) ? parseFloat(parent.rowGap) || 0 : 0;
    const part = height ? from / height : 0;
    const scaled = (value: string) => `${parseFloat(value) * part || 0}px`;
    return [
      {
        height: `${from}px`,
        minHeight: "0px",
        marginTop: `${(parseFloat(style.marginTop) || 0) * part - gap * (1 - part)}px`,
        marginBottom: scaled(style.marginBottom),
        paddingTop: scaled(style.paddingTop),
        paddingBottom: scaled(style.paddingBottom),
        opacity: part,
        overflow: "clip",
      },
      {
        height: `${height}px`,
        minHeight: "0px",
        marginTop: style.marginTop,
        marginBottom: style.marginBottom,
        paddingTop: style.paddingTop,
        paddingBottom: style.paddingBottom,
        opacity: 1,
        overflow: "clip",
      },
    ];
  };

  const enter = (element: HTMLElement, kind: InteractionMotion, parent: Node) => {
    let from = 0;
    for (const ghost of leaving) {
      if (ghost.parent !== parent || ghost.element.dataset.anim !== kind) continue;
      // Reopened while closing: carry on from the height it had reached.
      if (kind === "fold" && isNextTo(ghost.element, element)) {
        from = ghost.element.getBoundingClientRect().height;
        ghost.remove();
      } else if (kind === "pop") {
        ghost.remove();
      }
    }
    switch (kind) {
      case "pop": {
        origins.set(element, originWithin(element));
        element.style.transformOrigin = origins.get(element) ?? "";
        const animation = element.animate([{ scale: 0.9 }, { scale: 1 }], { duration: 260, easing: SPRING });
        element.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 120, easing: "ease-out" });
        animation.onfinish = () => {
          element.style.transformOrigin = "";
        };
        return;
      }
      case "overlay":
        // Blurring the whole window on every frame of the entry is what made
        // dialogs stutter, so the blur waits until the panel has arrived.
        element.dataset.animMoving = "";
        view.setTimeout(() => delete element.dataset.animMoving, 300);
        element.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 180, easing: "ease-out" });
        panelOf(element)?.animate([{ scale: 0.94, translate: "0 10px" }, { scale: 1, translate: "0 0" }], {
          duration: 320,
          easing: SPRING,
        });
        return;
      case "toast":
      case "fold": {
        const frames = foldFrames(element, from);
        if (kind === "toast") {
          element.animate([{ translate: "0 16px" }, { translate: "0 0" }], { duration: 320, easing: SPRING });
        }
        element.animate(frames ?? [{ opacity: 0 }, { opacity: 1 }], { duration: 260, easing: EASE });
        return;
      }
      case "drawer":
        element.animate([{ opacity: 0, translate: `${edgeOf(element, view)}px 0` }, { opacity: 1, translate: "0 0" }], {
          duration: 280,
          easing: EASE,
        });
        return;
      case "flip":
        element.animate(
          [
            { opacity: 0, transform: "perspective(900px) rotateX(-70deg)" },
            { opacity: 1, transform: "perspective(900px) rotateX(0)" },
          ],
          { duration: 320, easing: SPRING },
        );
        return;
      case "view":
        element.animate([{ opacity: 0, translate: "0 6px" }, { opacity: 1, translate: "0 0" }], {
          duration: 240,
          easing: EASE,
        });
    }
  };

  const leave = (
    element: HTMLElement,
    kind: InteractionMotion,
    parent: Node,
    previous: Node | null,
    next: Node | null,
  ) => {
    // An iframe reloads when it is put back.
    if (kind === "view" || kind === "flip" || element.querySelector("iframe")) return;
    const before = next?.parentNode === parent ? next : previous?.parentNode === parent ? previous.nextSibling : null;
    element.dataset.animLeaving = "";
    element.inert = true;
    element.removeAttribute("role");
    element.removeAttribute("aria-modal");
    element.setAttribute("aria-hidden", "true");
    for (const named of [element, ...element.querySelectorAll<HTMLElement>("[id], input[type=radio]")]) {
      if (!(named instanceof HTMLElement)) continue;
      named.removeAttribute("id");
      if (named instanceof HTMLInputElement && named.type === "radio") named.removeAttribute("name");
    }
    parent.insertBefore(element, before);
    for (const area of [element, ...element.querySelectorAll("*")]) {
      const top = scrolls.get(area);
      if (top) area.scrollTop = top;
    }

    let duration = 150;
    const play = (target: HTMLElement | null, frames: Keyframe[], easing = "ease-in") =>
      target?.animate(frames, { duration, easing, fill: "forwards" });
    if (kind === "pop") {
      // Back towards where it came from, not towards the press that closed it.
      element.style.transformOrigin = origins.get(element) ?? "";
      play(element, [{ opacity: 1, scale: 1 }, { opacity: 0, scale: 0.95 }]);
    } else if (kind === "overlay") {
      play(element, [{ opacity: 1 }, { opacity: 0 }]);
      play(panelOf(element), [{ scale: 1 }, { scale: 0.96 }]);
    } else if (kind === "drawer") {
      // A panel that is part of the page's columns gives its space back at once.
      if (!/absolute|fixed/.test(view.getComputedStyle(element).position)) return element.remove();
      play(element, [{ opacity: 1, translate: "0 0" }, { opacity: 0, translate: `${edgeOf(element, view)}px 0` }]);
    } else {
      const frames = foldFrames(element, 0);
      if (!frames) return element.remove();
      duration = 220;
      play(element, frames.reverse(), EASE);
    }
    // A timer, not the finish event: a hidden window stops sending those.
    const ghost: Leaving = {
      parent,
      element,
      remove: () => {
        view.clearTimeout(timer);
        leaving.delete(ghost);
        element.remove();
      },
    };
    const timer = view.setTimeout(() => ghost.remove(), duration);
    leaving.add(ghost);
  };

  const swapIcon = (before: Element, after: Element) => {
    if (!after.closest(CONTROL)) return;
    const turn = chevronTurn(before, after);
    if (turn !== null) {
      after.animate([{ rotate: `${turn}deg` }, { rotate: "0deg" }], { duration: 260, easing: SPRING });
      return;
    }
    after.animate([{ opacity: 0, scale: 0.6 }, { opacity: 1, scale: 1 }], { duration: 260, easing: SPRING });
  };

  const onMutations = (records: MutationRecord[]) => {
    if (!armed || reduced.matches || doc.hidden) return;
    const entries: [HTMLElement, InteractionMotion, Node][] = [];
    const exits: [HTMLElement, InteractionMotion, MutationRecord][] = [];
    const icons = new Map<Node, { removed: Element[]; added: Element[] }>();
    const folds = new Map<Node, number>();
    const moved = new Set<Element>();
    const count = (parent: Node, kind: InteractionMotion) => {
      if (kind === "fold") folds.set(parent, (folds.get(parent) ?? 0) + 1);
    };
    const icon = (record: MutationRecord, side: "removed" | "added", node: Element) => {
      const swap = icons.get(record.target) ?? { removed: [], added: [] };
      swap[side].push(node);
      icons.set(record.target, swap);
    };

    for (const record of records) {
      for (const node of record.removedNodes) {
        if (node instanceof SVGSVGElement) icon(record, "removed", node);
        const kind = kindOf(node);
        // Still connected means React moved it.
        if (node.isConnected && node.parentNode === record.target && (record.target as HTMLElement).dataset?.reorder !== undefined) {
          moved.add(record.target as Element);
        }
        if (!kind || node.isConnected || !record.target.isConnected) continue;
        if ((node as HTMLElement).dataset.animLeaving !== undefined) continue;
        exits.push([node as HTMLElement, kind, record]);
        count(record.target, kind);
      }
      for (const node of record.addedNodes) {
        if (node instanceof SVGSVGElement) icon(record, "added", node);
        const kind = kindOf(node);
        if (!kind || !node.isConnected) continue;
        const element = node as HTMLElement;
        if (element.dataset.animLeaving !== undefined) continue;
        if (records.some((other) => [...other.removedNodes].includes(element))) continue;
        entries.push([element, kind, record.target]);
        count(record.target, kind);
      }
    }

    for (const [element, kind, record] of exits) {
      if (kind === "fold" && (folds.get(record.target) ?? 0) > MAX_FOLDS_PER_STEP) continue;
      // A menu that gives way to another one just goes. Scrims cross-fade, so
      // the page never flashes between two dialogs, and rows both move: deleting
      // one in a shortened list also brings the next one in at the end.
      if (kind === "pop" && entries.some(([, other, parent]) => other === kind && parent === record.target)) continue;
      leave(element, kind, record.target, record.previousSibling, record.nextSibling);
    }
    moved.forEach(reorder);
    const reloaded = new Set(exits.map(([, , record]) => record.target as Node));
    const cascaded = new Map<Node, number>();
    for (const [element, kind, parent] of entries) {
      const rows = folds.get(parent) ?? 0;
      if (kind !== "fold" || rows <= MAX_FOLDS_PER_STEP) {
        enter(element, kind, parent);
      } else if (rows <= MAX_CASCADE && !reloaded.has(parent)) {
        // "Show more": the rows take their places at once and appear in turn.
        const index = cascaded.get(parent) ?? 0;
        cascaded.set(parent, index + 1);
        element.animate([{ opacity: 0, translate: "0 -4px" }, { opacity: 1, translate: "0 0" }], {
          duration: 200,
          delay: index * CASCADE_STEP,
          easing: EASE,
          fill: "backwards",
        });
      }
    }
    for (const { removed, added } of icons.values()) {
      if (removed.length === 1 && added.length === 1 && added[0].isConnected && added[0] !== removed[0]) {
        swapIcon(removed[0], added[0]);
      }
    }
  };

  const observer = new view.MutationObserver(onMutations);
  observer.observe(doc.body, { childList: true, subtree: true });
  const passive = { capture: true, passive: true } as const;
  doc.addEventListener("pointerdown", onPointer, passive);
  doc.addEventListener("keydown", onKey, passive);
  doc.addEventListener("click", onPress, passive);
  doc.addEventListener("scroll", onScroll, passive);
  return () => {
    observer.disconnect();
    doc.removeEventListener("pointerdown", onPointer, passive);
    doc.removeEventListener("keydown", onKey, passive);
    doc.removeEventListener("click", onPress, passive);
    doc.removeEventListener("scroll", onScroll, passive);
    for (const ghost of leaving) ghost.remove();
  };
}

function isNextTo(ghost: HTMLElement, element: HTMLElement): boolean {
  return ghost.nextElementSibling === element || ghost.previousElementSibling === element;
}

/** Drawers slide from the side of the window they sit on. */
function edgeOf(element: HTMLElement, view: Window): number {
  const rect = element.getBoundingClientRect();
  return rect.left + rect.width / 2 > view.innerWidth / 2 ? 28 : -28;
}
