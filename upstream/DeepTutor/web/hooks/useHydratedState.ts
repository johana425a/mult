"use client";

import {
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type Dispatch,
  type SetStateAction,
} from "react";

const subscribe = () => () => {};

/**
 * False only while server HTML is being hydrated. A component that mounts
 * later, because of a navigation, sees true on its very first render.
 */
export function useHydrated(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => true,
    () => false,
  );
}

/**
 * State that starts from a browser-only preference.
 *
 * Reading the preference in an effect paints the default first, which is
 * harmless once per page load but shows as a jump every time navigation
 * remounts the component. Here only hydration starts from the default.
 */
export function useHydratedState<T>(
  read: () => T,
  serverValue: T,
): [T, Dispatch<SetStateAction<T>>] {
  const hydrated = useHydrated();
  const [value, setValue] = useState<T>(() => (hydrated ? read() : serverValue));
  const pending = useRef(hydrated ? null : read);

  useLayoutEffect(() => {
    if (!pending.current) return;
    const readStored = pending.current;
    pending.current = null;
    setValue(readStored());
  }, []);

  return [value, setValue];
}
