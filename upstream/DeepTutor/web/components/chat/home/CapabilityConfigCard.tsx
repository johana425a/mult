"use client";

/**
 * CapabilityConfigCard — section card hosted at the bottom of the chat
 * Activity panel that holds the configuration form for the active
 * capability (Quiz / Animator / Visualize / Research).
 *
 * The body (the actual form) is provided by the parent as children so this
 * card stays agnostic of which fields the capability collects. Every field has
 * a default and the current values go out with the next message, so there is
 * nothing to confirm. A confirm step used to lock the send button while Enter
 * still sent, or dropped the text of a research request without a word.
 */

import { memo, type ReactNode } from "react";
import {
  BarChart3,
  Clapperboard,
  Microscope,
  PenLine,
  type LucideIcon,
} from "lucide-react";
import { useTranslation } from "react-i18next";

export type ConfigurableCapability =
  | "deep_question"
  | "math_animator"
  | "visualize"
  | "deep_research";

interface CapabilityChrome {
  icon: LucideIcon;
  label: string;
}

const CAPABILITY_CHROME: Record<ConfigurableCapability, CapabilityChrome> = {
  deep_question: { icon: PenLine, label: "Quiz settings" },
  math_animator: { icon: Clapperboard, label: "Animator settings" },
  visualize: { icon: BarChart3, label: "Visualize settings" },
  deep_research: { icon: Microscope, label: "Research settings" },
};

interface CapabilityConfigCardProps {
  capability: ConfigurableCapability;
  validationErrors?: string[];
  children: ReactNode;
}

function CapabilityConfigCardInner({
  capability,
  validationErrors,
  children,
}: CapabilityConfigCardProps) {
  const { t } = useTranslation();
  const { icon: Icon, label } = CAPABILITY_CHROME[capability];
  const hasErrors = !!validationErrors?.length;

  return (
    <section className="overflow-hidden rounded-xl border border-[var(--border)]/55 bg-[var(--card)] shadow-[0_1px_2px_color-mix(in_srgb,var(--foreground)_5%,transparent),0_4px_14px_color-mix(in_srgb,var(--foreground)_5%,transparent)]">
      <header className="flex items-center gap-2 border-b border-[var(--border)]/35 px-3.5 py-2.5">
        <Icon
          size={13}
          strokeWidth={1.8}
          className="shrink-0 text-[var(--muted-foreground)]"
        />
        <span className="flex-1 text-[12px] font-semibold tracking-[0.005em] text-[var(--foreground)]">
          {t(label)}
        </span>
      </header>
      {/* The form body provided by the parent (a bare ConfigPanel). */}
      <div>{children}</div>
      {hasErrors ? (
        <ul className="space-y-0.5 border-t border-[var(--border)]/30 bg-[color-mix(in_srgb,var(--destructive)_8%,transparent)] px-3.5 py-2 text-[11px] text-[var(--destructive)]">
          {validationErrors!.map((err, i) => (
            <li key={i}>• {err}</li>
          ))}
        </ul>
      ) : null}
      <footer className="border-t border-[var(--border)]/35 bg-[var(--background)]/40 px-3.5 py-2 text-[10.5px] text-[var(--muted-foreground)]">
        {t("Used for your next message.")}
      </footer>
    </section>
  );
}

const CapabilityConfigCard = memo(CapabilityConfigCardInner);
export default CapabilityConfigCard;
