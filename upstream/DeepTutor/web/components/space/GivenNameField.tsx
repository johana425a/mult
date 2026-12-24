"use client";

import { useTranslation } from "react-i18next";
import { isValidSkillName, slugifySkillName } from "@/lib/skill-slug";

/** The name of an answer style or a skill, in any language. */
export default function GivenNameField({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (name: string) => void;
  placeholder: string;
}) {
  const { t } = useTranslation();
  // Judged as it will be, not while pinyin is still being turned into characters.
  const name = slugifySkillName(value);
  const invalid = Boolean(name) && !isValidSkillName(name);
  return (
    <div>
      <label className="block">
        <span className="mb-1 block text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
          {t("Name")}
        </span>
        <input
          value={value}
          onChange={(event) => {
            const typed = event.target.value;
            // Changing the text of an input method while it composes ends it.
            const composing = (event.nativeEvent as InputEvent).isComposing;
            onChange(composing ? typed : slugifySkillName(typed));
          }}
          onCompositionEnd={(event) =>
            onChange(slugifySkillName(event.currentTarget.value))
          }
          aria-invalid={invalid}
          placeholder={placeholder}
          className={`w-full rounded-lg border bg-[var(--background)] px-3 py-2 text-[13px] outline-none transition-colors focus:border-[var(--foreground)]/25 ${
            invalid
              ? "border-red-400 dark:border-red-600"
              : "border-[var(--border)]"
          }`}
        />
      </label>
      <p
        className={`mt-1 text-[11px] transition-colors ${
          invalid
            ? "text-red-500 dark:text-red-400"
            : "text-[var(--muted-foreground)]/70"
        }`}
      >
        {t("Letters, digits, and hyphens, at most 64 characters.")}
      </p>
    </div>
  );
}
