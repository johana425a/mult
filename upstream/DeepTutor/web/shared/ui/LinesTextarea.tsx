"use client";

import { useState, type TextareaHTMLAttributes } from "react";

const cleaned = (text: string) =>
  text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

/**
 * A list edited as text, one entry per line.
 *
 * The list is cleaned, the text is not. Showing the cleaned list again after
 * every key took back the new line that was just started and the space after a
 * word, so an entry could not be added at all.
 */
export default function LinesTextarea({
  value,
  onChange,
  ...rest
}: Omit<
  TextareaHTMLAttributes<HTMLTextAreaElement>,
  "value" | "onChange" | "defaultValue"
> & {
  value: readonly string[];
  onChange: (lines: string[]) => void;
}) {
  const [typed, setTyped] = useState<string | null>(null);
  const list = value.join("\n");
  // A list changed from outside wins over what was typed before.
  const text = typed !== null && cleaned(typed).join("\n") === cleaned(list).join("\n") ? typed : list;
  return (
    <textarea
      {...rest}
      value={text}
      onChange={(event) => {
        setTyped(event.target.value);
        onChange(cleaned(event.target.value));
      }}
    />
  );
}
