"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRight, Check, Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useSettings } from "@/features/settings/store/SettingsStore";
import { findProviderModel, type ProviderModelPlace, type ProviderSource } from "@/lib/provider-registry";
import { orderedModelIds } from "@/lib/model-order";
import { modelTestKey } from "@/lib/model-settings";
import { randomUuid } from "@/lib/random-uuid";
import { RegistryModelIdField, registryPrimary } from "./RegistryControls";
import { subPanelClass } from "./shared";

/**
 * The step after a successful connection test, in the same place: pick one of
 * the account's models and start using it. The model has to answer first; then
 * the account is saved and the model becomes the default in one go. Names and
 * parameters stay on the model page.
 */
export function StartWithModel({ source }: { source: ProviderSource }) {
  const { t } = useTranslation();
  const { catalog, draft, modelTests, testRunning, applying, startUsingModel } = useSettings();
  const offered = orderedModelIds(
    (source.source.discovery?.models ?? [])
      .filter((item) => !item.services?.length || item.services.includes("llm"))
      .map((item) => item.id),
    "llm",
  );
  const [model, setModel] = useState("");
  const [tried, setTried] = useState<{ model: string; place: ProviderModelPlace } | null>(null);
  const [working, setWorking] = useState(false);
  const chosen = model.trim();
  const attempt = tried?.model === chosen ? tried : null;
  const test = attempt ? modelTests[modelTestKey("llm", attempt.place.profileId, attempt.place.modelId)] : undefined;
  const { active_profile_id: profileId, active_model_id: modelId } = catalog.services.llm;
  const existing = chosen ? findProviderModel(catalog, source, chosen) : null;
  const inUse = Boolean(existing && existing.profileId === profileId && existing.modelId === modelId);
  const start = async () => {
    const place = findProviderModel(draft, source, chosen) ?? attempt?.place ?? {
      profileId: `llm-profile-${randomUuid()}`,
      modelId: `llm-model-${randomUuid()}`,
    };
    setTried({ model: chosen, place });
    setWorking(true);
    try {
      await startUsingModel(source, chosen, place);
    } finally {
      setWorking(false);
    }
  };
  return (
    <section aria-label={t("Start using a model")} className={`space-y-3 p-4 ${subPanelClass}`}>
      <div>
        <p className="text-sm font-medium">{t("Start using a model")}</p>
        <p className="mt-1 text-[13px] leading-relaxed text-[var(--muted-foreground)]">
          {t("Pick a model. It is asked one short question; once it answers, this provider is saved and the model becomes your default.")}
        </p>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-[1_1_16rem]">
          <RegistryModelIdField
            label={t("Model")}
            value={model}
            options={offered}
            onChange={setModel}
            disabled={working}
            placeholder={t("Choose a listed model or enter a model ID")}
          />
        </div>
        <button
          type="button"
          className={registryPrimary}
          disabled={!chosen || working || applying || testRunning !== null || inUse}
          onClick={() => void start()}
        >
          {working ? <Loader2 size={14} className="animate-spin" /> : inUse ? <Check size={14} /> : null}
          {t(working ? "Checking the model…" : inUse ? "In use" : "Use this model")}
        </button>
      </div>
      <div aria-live="polite" className="text-[13px] leading-relaxed">
        {working ? null : inUse && existing ? (
          <p className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <span className="text-[var(--success)]">{t("{{model}} is now your default model.", { model: chosen })}</span>
            <Link href="/chat" className="inline-flex items-center gap-1 underline underline-offset-4">
              {t("Start a conversation")}
              <ArrowRight size={12} />
            </Link>
            <Link href={`/settings/llm?profile=${encodeURIComponent(existing.profileId)}`} className="text-[var(--muted-foreground)] underline underline-offset-4">
              {t("Adjust this model")}
            </Link>
          </p>
        ) : test?.state === "failed" ? (
          <p className="text-[var(--destructive)]">
            {t("This model did not answer, so nothing was changed.")} {test.message}
          </p>
        ) : test?.state === "success" ? (
          <p className="text-[var(--destructive)]">
            {t("The model answered, but the settings could not be saved. Try again.")}
          </p>
        ) : null}
      </div>
    </section>
  );
}
