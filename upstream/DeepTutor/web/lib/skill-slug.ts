/**
 * Names of answer styles and skills, in any language. They are the names of
 * their folders too; `services/given_names.py` has the same rule.
 */
const NAME = /^[\p{L}\p{N}][\p{L}\p{M}\p{N}-]{0,63}$/u;
/** Windows has no folder with one of these names. */
const DEVICE = /^(?:con|prn|aux|nul|(?:com|lpt)[1-9])$/;

export function slugifySkillName(raw: string): string {
  return raw
    .normalize("NFKC")
    .toLowerCase()
    .replace(/[\s_]+/g, "-")
    .replace(/[^\p{L}\p{M}\p{N}-]/gu, "")
    .replace(/-{2,}/g, "-")
    .replace(/^[-\p{M}]+/u, "");
}

export function isValidSkillName(value: string): boolean {
  return (
    NAME.test(value) &&
    !DEVICE.test(value) &&
    value === value.normalize("NFKC").toLowerCase()
  );
}
