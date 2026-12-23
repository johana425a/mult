"use client";

import { Component, useState, type ReactNode } from "react";
import { Info } from "lucide-react";
import { unstable_rethrow } from "next/navigation";
import { useTranslation } from "react-i18next";
import { reloadPage, reportFault } from "@/lib/page-fault";
import { isMissingScript } from "@/lib/script-loading";

interface PartBoundaryProps {
  /** Names the part in a problem report. The learner never sees it. */
  part: string;
  /** What the part shows. The part is drawn again when this changes. */
  content?: unknown;
  /** Takes the place of the usual line, for a part whose words can still be given. */
  fallback?: ReactNode;
  /** Room for the usual line where the part brings its own width. */
  className?: string;
  children: ReactNode;
}

interface PartBoundaryState {
  fault: { error: unknown } | null;
  content: unknown;
}

/**
 * Keeps a fault inside the part that has it (ADR 0066).
 *
 * Without a boundary, one card that cannot be drawn takes the whole page with
 * it: the conversation, the message box and the sidebar.
 */
export class PartBoundary extends Component<PartBoundaryProps, PartBoundaryState> {
  state: PartBoundaryState = { fault: null, content: this.props.content };

  static getDerivedStateFromError(error: unknown): Partial<PartBoundaryState> {
    // A redirect or a missing page is raised the same way, and is not a fault.
    unstable_rethrow(error);
    return { fault: { error } };
  }

  static getDerivedStateFromProps(
    { content }: PartBoundaryProps,
    state: PartBoundaryState,
  ): Partial<PartBoundaryState> | null {
    return Object.is(content, state.content) ? null : { content, fault: null };
  }

  componentDidCatch(error: unknown) {
    reportFault(this.props.part, error);
  }

  retry = async () => {
    // A script that did not arrive stays missing until the page is loaded again.
    if (!isMissingScript(this.state.fault?.error)) this.setState({ fault: null });
    else await reloadPage();
  };

  render() {
    if (!this.state.fault) return this.props.children;
    if (this.props.fallback !== undefined) return this.props.fallback;
    return <PartFault onRetry={this.retry} className={this.props.className} />;
  }
}

function PartFault({
  onRetry,
  className = "my-2",
}: {
  onRetry: () => Promise<void>;
  className?: string;
}) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  return (
    <p
      role="status"
      data-part-fault
      className={`flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] leading-[1.5] text-[var(--muted-foreground)] ${className}`}
    >
      <Info className="h-4 w-4 shrink-0" aria-hidden="true" />
      {t("This part could not be shown.")}
      <button
        type="button"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          void onRetry().finally(() => setBusy(false));
        }}
        className="rounded-md px-2 py-1 font-medium text-[var(--primary)] hover:bg-[var(--primary)]/10 disabled:opacity-50"
      >
        {t("Try again")}
      </button>
    </p>
  );
}
