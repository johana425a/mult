import { useInsertionEffect, useMemo, useRef, useState } from "react";

// A conversation draws every message again when something it hands to them is
// new, even if it says the same. These hooks keep the old one in that case.

type Callback = (...args: any[]) => any;

/** The same functions for as long as the same ones are given; each call reaches
 *  the latest version. */
export function useSteadyCallbacks<T extends { [K in keyof T]?: Callback }>(
  callbacks: T,
): T {
  const latest = useRef(callbacks);
  useInsertionEffect(() => {
    latest.current = callbacks;
  });
  const given = (Object.keys(callbacks) as (keyof T & string)[])
    .filter((name) => callbacks[name])
    .join(" ");
  return useMemo(
    () =>
      Object.fromEntries(
        given
          .split(" ")
          .filter(Boolean)
          .map((name) => [
            name,
            (...args: unknown[]) => latest.current[name as keyof T]?.(...args),
          ]),
      ) as T,
    [given],
  );
}

function withKept<K, V>(old: Map<K, V>, next: Map<K, V>): Map<K, V> {
  let same = old.size === next.size;
  const merged = new Map<K, V>();
  for (const [key, value] of next) {
    const before = old.get(key);
    const kept =
      old.has(key) &&
      (before === value || JSON.stringify(before) === JSON.stringify(value));
    merged.set(key, kept ? (before as V) : value);
    same &&= kept;
  }
  return same ? old : merged;
}

/** *next*, with each entry (and the map) that says the same as before kept. */
export function useSteadyMap<K, V>(next: Map<K, V>): Map<K, V> {
  const [old, setOld] = useState(next);
  const merged = useMemo(() => withKept(old, next), [old, next]);
  if (merged !== old) setOld(merged);
  return merged;
}

/** *next*, or the set from before when it has the same members. */
export function useSteadySet<T>(next: Set<T> | undefined): Set<T> | undefined {
  const [old, setOld] = useState(next);
  const same =
    old === next ||
    Boolean(old && next && old.size === next.size && [...next].every((item) => old.has(item)));
  if (!same) setOld(next);
  return same ? old : next;
}
