"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { FolderPlus, Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useHydrated } from "@/hooks/useHydratedState";
import Tooltip from "@/shared/ui/Tooltip";
import { canPickWorkspaceDirectory, pickWorkspaceDirectory } from "@/lib/deepsteam-desktop";
import { openWorkspaceFolder } from "@/lib/workspaces-api";
import { scopedUrl, selectWorkspace } from "@/lib/workspace-scope";
import { calmActionError } from "@/lib/learner-copy";
import { notify } from "@/lib/notifications";

/** True for Ctrl+O (Cmd+O on macOS) without Shift or Alt. */
export function isAddWorkspaceShortcut(event: Pick<KeyboardEvent, "ctrlKey" | "metaKey" | "shiftKey" | "altKey" | "key">): boolean {
  return (event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && (event.key === "o" || event.key === "O");
}

// One folder dialog at a time, whichever button or shortcut opened it.
let adding = false;

function useAddWorkspace() {
  const { t } = useTranslation();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const mounted = useHydrated();
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  const run = useCallback(async () => {
    if (adding) return;
    if (!canPickWorkspaceDirectory()) {
      router.push(scopedUrl("/settings/workspace"));
      return;
    }
    adding = true;
    setBusy(true);
    try {
      const folder = await pickWorkspaceDirectory();
      if (!folder) return;
      const row = await openWorkspaceFolder(folder);
      await selectWorkspace(row.workspace_id, "/chat");
    } catch (failure) {
      notify(calmActionError(failure, "open"), { tone: "info" });
    } finally {
      adding = false;
      if (alive.current) setBusy(false);
    }
  }, [router]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!isAddWorkspaceShortcut(event)) return;
      event.preventDefault();
      void run();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [run]);

  return {
    busy,
    mounted,
    run,
    title: t("Workspaces"),
    label: t("Add workspace"),
    hint: busy ? t("Adding workspace…") : t("Open a folder as a new workspace (Ctrl+O)"),
  };
}

/**
 * Add a folder as a new workspace from the sidebar (or with Ctrl+O): pick a
 * folder, register it, and open a new chat in it. Outside the desktop app the
 * button leads to the workspace settings.
 */
export function SidebarAddWorkspace({ variant }: { variant: "header" | "rail" }) {
  const add = useAddWorkspace();
  if (!add.mounted) return null;
  const icon = add.busy
    ? <Loader2 size={variant === "rail" ? 18 : 15} className="animate-spin" aria-hidden />
    : <FolderPlus size={variant === "rail" ? 18 : 15} strokeWidth={variant === "rail" ? 1.6 : 1.7} aria-hidden />;
  const button = (
    <button
      type="button"
      aria-label={add.label}
      aria-keyshortcuts="Control+O"
      aria-busy={add.busy}
      disabled={add.busy}
      onClick={() => void add.run()}
      className={variant === "rail"
        ? "mb-1 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-foreground/85 transition-all duration-150 hover:bg-background/60 hover:text-[var(--foreground)] disabled:opacity-60"
        : "flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-[var(--muted-foreground)] transition-colors hover:bg-background/60 hover:text-[var(--foreground)] disabled:opacity-60"}
    >
      {icon}
    </button>
  );
  if (variant === "rail") return <Tooltip label={add.hint} side="right">{button}</Tooltip>;
  return (
    <div data-ds-workspace-header="" className="mb-1 flex items-center gap-1 pl-2 pr-1">
      <span className="min-w-0 flex-1 truncate text-xs text-[var(--muted-foreground)]">{add.title}</span>
      <Tooltip label={add.hint} side="top">{button}</Tooltip>
    </div>
  );
}
