import type {
  ThinkingCapability,
  ThinkingConfig,
  ThinkingEffort,
  ThinkingLevel,
  ThinkingMode,
} from '@/lib/types/provider';
import { getCanonicalModelId } from './model-aliases';

/*
 * DeepSteam modification (r9 classroom reasoning): when the learner has not
 * chosen a reasoning setting, use the highest regular setting the model
 * supports (effort, level, toggle or bounded budget). Explicit choices,
 * including low effort and "off", are always kept exactly as chosen.
 */

/** Ascending effort order; `none`/`minimal` are "off-like", not regular levels. */
const EFFORT_ORDER: readonly ThinkingEffort[] = [
  'none',
  'minimal',
  'low',
  'medium',
  'high',
  'xhigh',
  'max',
];
const LEVEL_ORDER: readonly ThinkingLevel[] = ['minimal', 'low', 'medium', 'high'];
const OFF_LIKE_EFFORTS: ReadonlySet<ThinkingEffort> = new Set(['none', 'minimal']);

function highestRegularEffort(
  thinking: ThinkingCapability,
  fits: (effort: ThinkingEffort) => boolean = () => true,
): ThinkingEffort | undefined {
  const allowed = thinking.effortValues;
  if (!allowed?.length) return thinking.defaultEffort;
  for (let index = EFFORT_ORDER.length - 1; index >= 0; index -= 1) {
    const effort = EFFORT_ORDER[index];
    if (!OFF_LIKE_EFFORTS.has(effort) && allowed.includes(effort) && fits(effort)) return effort;
  }
  return thinking.defaultEffort ?? allowed[0];
}

/**
 * The highest regular effort whose manual reasoning budget (Anthropic
 * `budgetByEffort`) leaves room for an answer within `outputTokens`. Returns
 * undefined when the capability has no manual effort budgets or none fits.
 */
export function highestEffortWithinOutput(
  thinking: ThinkingCapability | undefined,
  outputTokens: number,
): ThinkingEffort | undefined {
  const budgets =
    thinking?.anthropicThinking?.type === 'enabled'
      ? thinking.anthropicThinking.budgetByEffort
      : undefined;
  if (!thinking || !budgets) return undefined;
  const fits = (effort: ThinkingEffort) => {
    const budget = budgets[effort === 'xhigh' ? 'max' : effort];
    return typeof budget === 'number' && budget < outputTokens;
  };
  const effort = highestRegularEffort(thinking, fits);
  return effort && fits(effort) ? effort : undefined;
}

function highestRegularLevel(thinking: ThinkingCapability): ThinkingLevel | undefined {
  const allowed = thinking.levelValues;
  if (!allowed?.length) return thinking.defaultLevel;
  for (let index = LEVEL_ORDER.length - 1; index >= 0; index -= 1) {
    const level = LEVEL_ORDER[index];
    if (level !== 'minimal' && allowed.includes(level)) return level;
  }
  return thinking.defaultLevel ?? allowed[0];
}

/** The largest bounded budget; the server further limits it to the actual
 * output ceiling of the resolved model (see lib/server/resolve-model.ts). */
function highestBudget(thinking: ThinkingCapability): number | undefined {
  const max = thinking.budgetRange?.max;
  return typeof max === 'number' && Number.isFinite(max) && max > 0
    ? Math.round(max)
    : thinking.defaultBudgetTokens;
}

export function getThinkingConfigKey(providerId: string, modelId: string): string {
  return `${providerId}:${getCanonicalModelId(providerId, modelId)}`;
}

export function supportsConfigurableThinking(
  thinking?: ThinkingCapability,
): thinking is ThinkingCapability {
  return !!thinking?.control && thinking.control !== 'none' && !!thinking.requestAdapter;
}

export function clampBudgetForCapability(
  thinking: ThinkingCapability,
  budgetTokens?: number,
): number | undefined {
  const range = thinking.budgetRange;
  if (!range || typeof budgetTokens !== 'number' || Number.isNaN(budgetTokens)) {
    return undefined;
  }
  if (budgetTokens === -1 && range.allowDynamic) return -1;
  return Math.max(range.min, Math.min(range.max, Math.round(budgetTokens)));
}

export function getThinkingMode(
  config?: ThinkingConfig,
): 'disabled' | 'enabled' | 'auto' | undefined {
  if (!config) return undefined;
  if (config.mode && config.mode !== 'default') return config.mode;
  if (config.enabled === false) return 'disabled';
  if (config.enabled === true) return 'enabled';
  return undefined;
}

export function pickThinkingEffort(
  thinking: ThinkingCapability,
  config: ThinkingConfig,
): ThinkingEffort | undefined {
  const allowed = thinking.effortValues;
  if (!allowed?.length) return undefined;
  if (config.effort && allowed.includes(config.effort)) return config.effort;

  const mode = getThinkingMode(config);
  if (mode === 'disabled') {
    return (
      (allowed.includes('none') && 'none') ||
      (allowed.includes('minimal') && 'minimal') ||
      (allowed.includes('low') && 'low') ||
      thinking.defaultEffort
    );
  }
  // Enabled without a chosen intensity: the highest regular effort.
  if (mode === 'enabled') return highestRegularEffort(thinking);
  return undefined;
}

export function pickThinkingLevel(
  thinking: ThinkingCapability,
  config: ThinkingConfig,
): ThinkingLevel | undefined {
  const allowed = thinking.levelValues;
  if (!allowed?.length) return undefined;
  if (config.level && allowed.includes(config.level)) return config.level;

  const mode = getThinkingMode(config);
  if (mode === 'disabled') {
    return (
      (allowed.includes('minimal') && 'minimal') ||
      (allowed.includes('low') && 'low') ||
      thinking.defaultLevel
    );
  }
  // Enabled without a chosen level: the highest regular level.
  if (mode === 'enabled') return highestRegularLevel(thinking);
  return undefined;
}

export function pickThinkingBudget(
  thinking: ThinkingCapability,
  config: ThinkingConfig,
): number | undefined {
  const range = thinking.budgetRange;
  if (!range) return undefined;

  const mode = getThinkingMode(config);
  if (mode === 'disabled' && range.disableValue !== undefined) {
    return range.disableValue;
  }

  const rawBudget =
    typeof config.budgetTokens === 'number' ? config.budgetTokens : thinking.defaultBudgetTokens;
  return clampBudgetForCapability(thinking, rawBudget);
}

function defaultModeForCapability(thinking: ThinkingCapability): ThinkingMode {
  return thinking.defaultMode ?? (thinking.defaultEnabled === false ? 'disabled' : 'enabled');
}

/**
 * Default used only when no reasoning setting was chosen: the highest regular
 * setting the model supports. Budget defaults are the top of the supported
 * range; callers that know the real output ceiling must bound them.
 */
export function getDefaultThinkingConfig(
  thinking?: ThinkingCapability,
): ThinkingConfig | undefined {
  if (!supportsConfigurableThinking(thinking)) return undefined;

  switch (thinking.control) {
    case 'effort': {
      const effort = highestRegularEffort(thinking);
      return effort
        ? { mode: effort === 'none' ? 'disabled' : 'enabled', effort }
        : { mode: defaultModeForCapability(thinking) };
    }
    case 'level': {
      const level = highestRegularLevel(thinking);
      return level ? { mode: 'enabled', level } : { mode: defaultModeForCapability(thinking) };
    }
    case 'toggle':
    case 'mode':
      return { mode: 'enabled' };
    case 'toggle-budget':
    case 'budget-only':
      return { mode: 'enabled', budgetTokens: highestBudget(thinking) };
    default:
      return undefined;
  }
}

function hasExplicitThinkingChoice(config: ThinkingConfig | undefined): config is ThinkingConfig {
  if (!config) return false;
  return (
    getThinkingMode(config) !== undefined ||
    config.effort !== undefined ||
    config.level !== undefined ||
    typeof config.budgetTokens === 'number'
  );
}

export function normalizeThinkingConfig(
  thinking: ThinkingCapability | undefined,
  config: ThinkingConfig | undefined,
): ThinkingConfig | undefined {
  if (!supportsConfigurableThinking(thinking)) return undefined;
  // Nothing chosen: the highest regular supported setting.
  if (!hasExplicitThinkingChoice(config)) return getDefaultThinkingConfig(thinking);

  const mode = getThinkingMode(config);

  switch (thinking.control) {
    case 'effort': {
      const effort = pickThinkingEffort(thinking, config) ?? highestRegularEffort(thinking);
      if (!effort) return undefined;
      return { mode: effort === 'none' ? 'disabled' : 'enabled', effort };
    }
    case 'level': {
      const level = pickThinkingLevel(thinking, config) ?? highestRegularLevel(thinking);
      if (!level) return undefined;
      return { mode: 'enabled', level };
    }
    case 'toggle':
      return { mode: mode ?? 'enabled' };
    case 'toggle-budget': {
      // An explicit budget is kept (within the supported range); enabling
      // without a budget keeps the catalog's conservative default, because
      // the request adapter does not know the real output ceiling.
      const budget = pickThinkingBudget(thinking, config);
      return {
        mode: mode ?? 'enabled',
        budgetTokens: budget ?? thinking.defaultBudgetTokens,
      };
    }
    case 'budget-only': {
      const budget = pickThinkingBudget(thinking, config);
      return {
        mode: 'enabled',
        budgetTokens: budget ?? thinking.defaultBudgetTokens,
      };
    }
    case 'mode':
      return { mode: mode ?? 'enabled' };
    default:
      return undefined;
  }
}

export function getThinkingDisplayValue(
  thinking: ThinkingCapability | undefined,
  config: ThinkingConfig | undefined,
): string | undefined {
  const normalized =
    normalizeThinkingConfig(thinking, config) ?? getDefaultThinkingConfig(thinking);
  if (!supportsConfigurableThinking(thinking) || !normalized) return undefined;

  if (thinking.control === 'effort') return normalized.effort;
  if (thinking.control === 'level') return normalized.level;
  if (thinking.control === 'budget-only') {
    return normalized.budgetTokens === -1 ? 'dynamic' : `${normalized.budgetTokens ?? ''}`;
  }
  if (thinking.control === 'toggle-budget') {
    if (normalized.mode === 'disabled') return 'off';
    if (normalized.budgetTokens === -1 && thinking.budgetRange?.allowDynamic) return 'auto';
    return normalized.budgetTokens && normalized.budgetTokens !== -1
      ? `${normalized.budgetTokens}`
      : 'on';
  }
  if (thinking.control === 'mode') return normalized.mode;
  return normalized.mode === 'disabled' ? 'off' : 'on';
}
