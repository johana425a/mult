"use client";

import Tooltip from "@/shared/ui/Tooltip";
import { LogOut } from "lucide-react";
import { useTranslation } from "react-i18next";
import { logout } from "@/lib/auth";
import { useAuthStatus } from "@/hooks/useAuthStatus";

interface LogoutButtonProps {
  collapsed?: boolean;
}

export function LogoutButton({ collapsed = false }: LogoutButtonProps) {
  const { t } = useTranslation();
  const { enabled } = useAuthStatus();

  if (!enabled) return null;

  if (collapsed) {
    return (
      <Tooltip label={t("Sign out")} side="top">
        <button
          onClick={() => void logout()}
          className="rounded-lg p-2 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--background)]/50 hover:text-red-500"
          aria-label={t("Sign out")}
        >
          <LogOut size={16} strokeWidth={1.5} />
        </button>
      </Tooltip>
    );
  }

  return (
    <button
      onClick={() => void logout()}
      className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-[13.5px] text-[var(--muted-foreground)] transition-colors hover:bg-[var(--background)]/50 hover:text-red-500"
    >
      <LogOut size={16} strokeWidth={1.5} />
      <span>{t("Sign out")}</span>
    </button>
  );
}
