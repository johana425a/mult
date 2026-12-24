"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  type HTMLAttributes,
} from "react";

import { useFileDrop } from "@/hooks/useFileDrop";

type Take = (files: File[]) => void;

const Surroundings = createContext<{
  dragging: boolean;
  /** Names who takes the files; returns how to end that. */
  sendTo: (take: Take) => () => void;
} | null>(null);

/**
 * A conversation with its message box. A file dropped on the answers reaches
 * the box as if it had been dropped there; it used to do nothing.
 */
export function FileDropArea({
  as: Element = "div",
  ...rest
}: HTMLAttributes<HTMLElement> & { as?: "div" | "aside" | "section" }) {
  const box = useRef<Take | null>(null);
  const { dragging, area } = useFileDrop(
    useCallback((files: File[]) => box.current?.(files), []),
    { picturesOfPages: false },
  );
  const sendTo = useCallback((take: Take) => {
    box.current = take;
    return () => {
      if (box.current === take) box.current = null;
    };
  }, []);
  const surroundings = useMemo(() => ({ dragging, sendTo }), [dragging, sendTo]);
  return (
    <Surroundings.Provider value={surroundings}>
      <Element {...rest} {...area} />
    </Surroundings.Provider>
  );
}

/** For a message box: takes the files dropped on it and on the FileDropArea around it. */
export function useDroppedFiles(take: Take) {
  const around = useContext(Surroundings);
  const own = useFileDrop(take);
  const sendTo = around?.sendTo;
  useEffect(() => sendTo?.(take), [sendTo, take]);
  return { dragging: own.dragging || Boolean(around?.dragging), area: own.area };
}
