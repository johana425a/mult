"use client";

import { useEffect, useState } from "react";

/** What the open form holds, and whether it is about to go on in another workspace. */
const held = new Map<string, unknown>();
let goesOn = false;

/** Called right before a form opens again in the workspace just chosen in it. */
export function carryForm() {
  goesOn = true;
}

/**
 * State of a form in which the learner can choose where to save. Another
 * workspace builds the whole page anew, so what was filled in is handed over
 * in memory (it may be a file) and `resume` drops what belonged to the old
 * place. Closing the form ends it.
 */
export function useCarriedState<T>(
  name: string,
  start: () => T,
  resume: (value: T) => T = (value) => value,
) {
  const state = useState<T>(() =>
    goesOn && held.has(name) ? resume(held.get(name) as T) : start(),
  );
  const [value] = state;
  useEffect(() => {
    held.set(name, value);
  }, [name, value]);
  useEffect(() => {
    goesOn = false;
    return () => {
      if (!goesOn) held.delete(name);
    };
  }, [name]);
  return state;
}
