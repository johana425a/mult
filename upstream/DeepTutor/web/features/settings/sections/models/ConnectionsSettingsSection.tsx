"use client";

import { useTranslation } from "react-i18next";

import { ProvidersWorkspace } from "@/components/settings/ProvidersWorkspace";
import { SettingsPageHeader } from "@/components/settings/shared";

export default function ConnectionsSettingsPage() {
  const { t } = useTranslation();
  return (
    <div>
      <SettingsPageHeader
        title={t("Providers")}
        description={t(
          "Add the service you use, enter its key and test it. A chat model can then be chosen right there; other kinds of models have their own pages.",
        )}
      />
      <ProvidersWorkspace />
    </div>
  );
}
