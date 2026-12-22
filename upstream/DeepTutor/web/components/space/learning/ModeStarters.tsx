"use client";

import { Compass, Flag, Sparkles, type LucideIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { MasteryMode } from "@/lib/mastery-mode";

/** Only for a goal with chosen materials; any other goal gets a plain outline. */
const FROM_MATERIALS = "Draft an outline from the materials I chose";

/**
 * Ways in, per mode. What "start" means is not the same in all three. `ask` is
 * what the tutor is told when it has to be more exact than the button.
 */
const STARTERS: Record<
  MasteryMode,
  readonly { icon: LucideIcon; key: string; ask?: string }[]
> = {
  outline: [
    { icon: Compass, key: FROM_MATERIALS },
    { icon: Sparkles, key: "Ask me a few things first, then propose an outline" },
    { icon: Flag, key: "I want to talk about how far I need to get" },
  ],
  study: [
    {
      icon: Compass,
      key: "Start with a quick check of what I already know",
      ask: "Ask me one multiple-choice question first, without teaching. Then decide from my answer what to teach.",
    },
    {
      icon: Sparkles,
      key: "Teach me from intuition and one concrete example",
      ask: "Explain this point with an intuition and one concrete example, then ask me to put it into my own words.",
    },
    {
      icon: Flag,
      key: "Give me a challenging question right away",
      ask: "Give me a hard multiple-choice question right away, without teaching first.",
    },
  ],
  review: [
    { icon: Compass, key: "Review what is due today" },
    { icon: Sparkles, key: "Go back over what I found hardest" },
    { icon: Flag, key: "Test me on everything I have mastered" },
  ],
};

export function ModeStarters({
  mode,
  hasMaterials,
  disabled,
  onStart,
}: {
  mode: MasteryMode;
  hasMaterials: boolean;
  disabled: boolean;
  onStart: (prompt: string) => void;
}) {
  const { t } = useTranslation();
  const label = (key: string) =>
    !hasMaterials && key === FROM_MATERIALS ? t("Draft an outline for this goal") : t(key);
  return (
    <div className="grid w-full gap-2 sm:grid-cols-3">
      {STARTERS[mode].map(({ icon: Icon, key, ask }) => (
        <button
          key={key}
          type="button"
          onClick={() => onStart(ask ? t(ask) : label(key))}
          disabled={disabled}
          className="group rounded-lg border border-[var(--border)] bg-[var(--card)] p-4 text-left transition hover:-translate-y-0.5 hover:border-[var(--primary)]/35 disabled:opacity-50"
        >
          <Icon className="h-4 w-4 text-[var(--primary)]" />
          <span className="mt-3 block text-xs font-medium leading-5 text-[var(--foreground)]">
            {label(key)}
          </span>
        </button>
      ))}
    </div>
  );
}
