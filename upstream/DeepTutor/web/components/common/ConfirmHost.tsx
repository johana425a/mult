"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { hostConfirm, type ConfirmQuestion } from "@/lib/ask-confirm";

interface Asked extends ConfirmQuestion {
  answer: (yes: boolean) => void;
}

/** Shows the questions of `askConfirm`, one after another. */
export default function ConfirmHost() {
  const { t } = useTranslation();
  const [asked, setAsked] = useState<Asked[]>([]);

  useEffect(
    () =>
      hostConfirm(
        question =>
          new Promise(answer => setAsked(waiting => [...waiting, { ...question, answer }])),
      ),
    [],
  );

  const question = asked[0];
  const settle = (yes: boolean) => {
    question?.answer(yes);
    setAsked(waiting => waiting.slice(1));
  };
  return (
    <ConfirmDialog
      open={Boolean(question)}
      title={question?.title ?? ""}
      confirmLabel={question?.action ?? t("Delete")}
      tone="danger"
      onConfirm={() => settle(true)}
      onCancel={() => settle(false)}
    >
      {question?.detail && <p className="whitespace-pre-line">{question.detail}</p>}
    </ConfirmDialog>
  );
}
