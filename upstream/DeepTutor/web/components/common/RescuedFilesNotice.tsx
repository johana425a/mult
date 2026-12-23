"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import Modal from "@/components/common/Modal";
import { Button } from "@/components/ui/Button";
import { forgetRescuedFiles, loadRescuedFiles, rescuedText, type RescuedFile } from "@/lib/rescued-files";

/** Says once that a damaged file was replaced, what came back, and where the old one is (ADR 0025). */
export default function RescuedFilesNotice() {
  const { t } = useTranslation();
  const [files, setFiles] = useState<RescuedFile[]>([]);

  useEffect(() => {
    let gone = false;
    const look = () => {
      loadRescuedFiles().then(
        found => {
          if (!gone && found.length) setFiles(found);
        },
        () => {},
      );
    };
    look();
    // Damage can also be met while the page is open.
    window.addEventListener("focus", look);
    return () => {
      gone = true;
      window.removeEventListener("focus", look);
    };
  }, []);

  const close = () => {
    void forgetRescuedFiles(files).catch(() => {});
    setFiles([]);
  };
  return (
    <Modal
      isOpen={files.length > 0}
      onClose={close}
      title={t("A damaged file was replaced")}
      closeOnBackdrop={false}
      footer={<Button onClick={close}>{t("Got it")}</Button>}
    >
      <div className="space-y-4 px-5 py-4 text-sm leading-relaxed text-[var(--foreground)]">
        {files.map(file => (
          <div key={file.kept} className="space-y-1.5">
            <p>{t(...rescuedText(file))}</p>
            <p className="text-[var(--muted-foreground)]">
              {t("The damaged file was kept:")} <span className="break-all">{file.kept}</span>
            </p>
          </div>
        ))}
        <p className="text-[var(--muted-foreground)]">
          {t("This happens when a drive is unplugged while it is written to, or when the disk has faults. If it happens again, copy your data to another disk.")}
        </p>
      </div>
    </Modal>
  );
}
