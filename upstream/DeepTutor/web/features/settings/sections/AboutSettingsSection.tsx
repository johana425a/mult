"use client";

import { ArrowUpRight, Github } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import {
  SettingRow,
  SettingSection,
  SettingsPageHeader,
} from "@/components/settings/shared";
import { fetchDeepSteamVersion, type DeepSteamVersion } from "@/lib/app-update";
import { PRODUCT_NAME } from "@/lib/product-brand";
import { normalizeVersionTag, releaseName } from "@/lib/version";

/**
 * Which DeepSteam this is, and where the next one comes from. The engine has an
 * update service of its own for its Python package. It has no place here:
 * DeepSteam is updated with its installer.
 */
export default function AboutSettingsPage() {
  const { t, i18n } = useTranslation();
  const [version, setVersion] = useState<DeepSteamVersion | null>(null);
  const zh = i18n.language?.toLowerCase().startsWith("zh");

  useEffect(() => {
    const controller = new AbortController();
    fetchDeepSteamVersion(controller.signal)
      .then(setVersion)
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  const number = version?.deepsteam_version || "—";
  const home = version?.repository;

  return (
    <div className="pb-8">
      <SettingsPageHeader
        title={zh ? `关于 ${PRODUCT_NAME}` : `About ${PRODUCT_NAME}`}
        description={
          zh ? "版本、更新说明与源代码。" : "Version, release notes, and source code."
        }
      />

      <section className="relative mb-10 overflow-hidden border-y border-[var(--border)]/60 py-7">
        <div
          aria-hidden
          className="pointer-events-none absolute -right-12 -top-16 h-40 w-40 rounded-full border-[28px] border-[var(--foreground)]/[0.025]"
        />
        <div className="relative font-serif text-[38px] font-semibold leading-none tracking-[-0.035em] text-[var(--foreground)]">
          {releaseName(version?.deepsteam_version) ?? number}
        </div>
      </section>

      <SettingSection title={t("Software")}>
        <SettingRow
          title={zh ? "完整版本号" : "Full version number"}
          description={
            zh ? "反馈问题时请附上它。" : "Please include it when you report a problem."
          }
          control={<CodeValue value={number} />}
        />
        <SettingRow
          title={zh ? "DeepSteam 引擎版本" : "DeepSteam engine version"}
          control={<CodeValue value={normalizeVersionTag(version?.engine_version) ?? "—"} />}
        />
      </SettingSection>

      {home && (
        <SettingSection title={t("Project")}>
          <ResourceRow
            title={zh ? "新版本与更新说明" : "New versions and release notes"}
            description={
              zh ? "在 GitHub 下载新版本的安装程序" : "Download the installer of a new version from GitHub"
            }
            href={`${home}/releases`}
            icon={<ArrowUpRight className="h-4 w-4" />}
          />
          <ResourceRow
            title={t("GitHub")}
            description={t("Source code, issues, and contributions")}
            href={home}
            icon={<Github className="h-4 w-4" />}
          />
        </SettingSection>
      )}
    </div>
  );
}

function CodeValue({ value }: { value: string }) {
  return (
    <code className="rounded-md bg-[var(--accent)]/60 px-2 py-1 text-[11.5px] tabular-nums text-[var(--foreground)]">
      {value}
    </code>
  );
}

function ResourceRow({
  title,
  description,
  href,
  icon,
}: {
  title: string;
  description: string;
  href: string;
  icon: ReactNode;
}) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer noopener"
      className="group flex items-center justify-between gap-5 border-t border-[var(--border)]/50 py-3.5 first:border-t-0"
    >
      <div>
        <div className="text-[13.5px] font-medium text-[var(--foreground)]">
          {title}
        </div>
        <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
          {description}
        </p>
      </div>
      <span className="text-[var(--muted-foreground)] transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-[var(--foreground)]">
        {icon}
      </span>
    </a>
  );
}
