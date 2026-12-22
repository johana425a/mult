"use client";

import { useEffect } from "react";
import { useTranslation } from "react-i18next";

import { notify } from "@/lib/notifications";
import { charactersCutByPaste } from "@/lib/paste-limit";

/** Says so when a text box could not take all of a pasted text. */
export default function PasteLimitNotice() {
  const { t } = useTranslation();
  useEffect(() => {
    const onPaste = (event: ClipboardEvent) => {
      const cut = charactersCutByPaste(event);
      if (cut > 0) {
        notify(
          t(
            "This box is full: the last {{cut}} characters of the text you pasted were left out.",
            { cut },
          ),
          { tone: "error" },
        );
      }
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [t]);
  return null;
}
