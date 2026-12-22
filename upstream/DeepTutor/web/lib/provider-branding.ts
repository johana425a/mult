/** Provider presentation only. IDs, protocols and saved account names stay intact.
 * Asset provenance is recorded in public/provider-icons/sources.json. */
export type ProviderIconSpec = { file: string; mono?: boolean; darkFile?: string };
export const PROVIDER_ICONS: Readonly<Record<string, ProviderIconSpec>> = {
  aihubmix: { file: "aihubmix-color.svg" },
  aliyun: { file: "bailian-color.svg" },
  aliyun_iqs: { file: "alibabacloud-color.svg" },
  anthropic: { file: "anthropic.svg", mono: true },
  api_route: { file: "api-route.png" },
  atlascloud: { file: "atlascloud.svg", mono: true },
  azure_openai: { file: "azure-color.svg" },
  baidu: { file: "baidu-color.svg" },
  bocha: { file: "bocha-color.svg" },
  brave: { file: "brave.svg" },
  byteplus: { file: "byteplus.png" },
  byteplus_coding_plan: { file: "byteplus.png" },
  cheaperinference: { file: "cheaperinference.svg" },
  codebuddy: { file: "codebuddy-official.svg" },
  cohere: { file: "cohere-color.svg" },
  dashscope: { file: "bailian-color.svg" },
  deepseek: { file: "deepseek-color.svg" },
  doubao: { file: "doubao.png" },
  duckduckgo: { file: "duckduckgo.svg" },
  edenai: { file: "edenai.png", darkFile: "edenai-dark.png" },
  exa: { file: "exa-color.svg" },
  firecrawl: { file: "firecrawl-color.svg" },
  futureinfra: { file: "futureinfra.svg" },
  gemini: { file: "gemini-color.svg" },
  github_copilot: { file: "githubcopilot.svg", mono: true },
  google: { file: "gemini-color.svg" },
  groq: { file: "groq.svg", mono: true },
  jina: { file: "jina.svg", mono: true },
  lemonade: { file: "lemonade.ico" },
  llama_cpp: { file: "llama-cpp.svg", darkFile: "llama-cpp-dark.svg" },
  lm_studio: { file: "lmstudio.svg", mono: true },
  minimax: { file: "minimax-color.svg" },
  minimax_anthropic: { file: "minimax-color.svg" },
  mistral: { file: "mistral-color.svg" },
  moonshot: { file: "moonshot.svg", mono: true },
  novita: { file: "novita-official.svg", mono: true },
  nvidia_nim: { file: "nvidia-color.svg" },
  opper: { file: "opper.png", darkFile: "opper-dark.png" },
  ollama: { file: "ollama.svg", mono: true },
  openai: { file: "openai.svg", mono: true },
  openai_codex: { file: "openai.svg", mono: true },
  openrouter: { file: "openrouter.svg", mono: true },
  orcarouter: { file: "orcarouter.png" },
  ovms: { file: "openvino.ico" },
  perplexity: { file: "perplexity-color.svg" },
  qianfan: { file: "baiducloud-color.svg" },
  requesty: { file: "requesty.png" },
  searxng: { file: "searxng.svg" },
  serper: { file: "serper.png" },
  serply: { file: "serply.png" },
  siliconflow: { file: "siliconcloud-color.svg" },
  stepfun: { file: "stepfun-color.svg" },
  tavily: { file: "tavily-color.svg" },
  unifically: { file: "unifically.webp" },
  vllm: { file: "vllm-color.svg" },
  volcengine: { file: "volcengine-color.svg" },
  volcengine_coding_plan: { file: "volcengine-color.svg" },
  volcengine_speech: { file: "volcengine-color.svg" },
  xiaomi_mimo: { file: "xiaomimimo.svg", mono: true },
  zhipu: { file: "zhipu-color.svg" },
  // Regional and worldwide providers registered by the backend (2026-10-15).
  siliconflow_global: { file: "siliconcloud-color.svg" },
  moonshot_global: { file: "moonshot.svg", mono: true },
  dashscope_intl: { file: "bailian-color.svg" },
  dashscope_us: { file: "bailian-color.svg" },
  zai_global: { file: "zai.svg", mono: true },
  minimax_cn: { file: "minimax-color.svg" },
  xai: { file: "xai.svg", mono: true },
  upstage: { file: "upstage-color.svg" },
  hunyuan: { file: "hunyuan-color.svg" },
  baichuan: { file: "baichuan-color.svg" },
  together: { file: "together-color.svg" },
  fireworks: { file: "fireworks-color.svg" },
  deepinfra: { file: "deepinfra-color.svg" },
  cerebras: { file: "cerebras-color.svg" },
  sambanova: { file: "sambanova-color.svg" },
  huggingface: { file: "huggingface-color.svg" },
  nebius: { file: "nebius.svg", mono: true },
  vercel_ai_gateway: { file: "vercel.svg", mono: true },
  github_models: { file: "github.svg", mono: true },
};

const PROVIDER_ALIASES: Readonly<Record<string, string>> = {
  "y-api": "y_api",
  "yapi": "y_api",
  "azure": "azure_openai",
  "azure-openai": "azure_openai",
  "azureopenai": "azure_openai",
  "google_genai": "gemini",
  "claude": "anthropic",
  "github-copilot": "github_copilot",
  "openai-codex": "openai_codex",
  "codebuddy-code": "codebuddy",
  "codebuddy_code": "codebuddy",
  "workbuddy": "codebuddy",
  "lm-studio": "lm_studio",
  "atlas": "atlascloud",
  "atlas_cloud": "atlascloud",
  "atlas-cloud": "atlascloud",
  "eden_ai": "edenai",
  "novita_ai": "novita",
  "orca_router": "orcarouter",
  "orca-router": "orcarouter",
  "cheaper_inference": "cheaperinference",
  "api route": "api_route",
  "future_infra": "futureinfra",
  "volcenginecodingplan": "volcengine_coding_plan",
  "bytepluscodingplan": "byteplus_coding_plan"
};

const PROVIDER_NAMES: Readonly<Record<string, { name: string; labels: string[] }>> = {
  aihubmix: {"name": "AiHubMix", "labels": ["AiHubMix"]},
  siliconflow: {"name": "SiliconFlow", "labels": ["SiliconFlow"]},
  volcengine: {"name": "VolcEngine", "labels": ["VolcEngine", "Volcengine Ark (Seedream)", "Volcengine Ark (Seedance)"]},
  volcengine_coding_plan: {"name": "VolcEngine", "labels": ["VolcEngine Coding Plan"]},
  volcengine_speech: {"name": "VolcEngine Speech (Doubao)", "labels": ["Volcengine Speech (Doubao)"]},
  deepseek: {"name": "DeepSeek", "labels": ["DeepSeek"]},
  zhipu: {"name": "Zhipu AI", "labels": ["Zhipu AI", "Zhipu"]},
  dashscope: {"name": "DashScope", "labels": ["DashScope", "Aliyun DashScope"]},
  aliyun: {"name": "DashScope", "labels": ["Aliyun DashScope"]},
  aliyun_iqs: {"name": "Aliyun IQS", "labels": ["Aliyun IQS"]},
  moonshot: {"name": "Moonshot AI", "labels": ["Moonshot", "Moonshot AI"]},
  minimax: {"name": "MiniMax", "labels": ["MiniMax"]},
  minimax_anthropic: {"name": "MiniMax", "labels": ["MiniMax (Anthropic)"]},
  stepfun: {"name": "StepFun", "labels": ["Step Fun", "StepFun"]},
  xiaomi_mimo: {"name": "Xiaomi MiMo", "labels": ["Xiaomi MIMO", "Xiaomi MiMo"]},
  qianfan: {"name": "Baidu Qianfan", "labels": ["Qianfan", "Baidu Qianfan"]},
  bocha: {"name": "Bocha", "labels": ["Bocha"]},
  doubao: {"name": "Doubao", "labels": ["Doubao"]},
  codebuddy: {"name": "CodeBuddy", "labels": ["CodeBuddy/WorkBuddy", "CodeBuddy"]},
  baidu: {"name": "Baidu", "labels": ["Baidu"]},
};

export function canonicalProviderBrand(provider?: string | null): string {
  const key = provider?.trim().toLowerCase() ?? "";
  return Object.hasOwn(PROVIDER_ALIASES, key) ? PROVIDER_ALIASES[key] : key;
}

export function providerIconSpec(provider?: string | null): ProviderIconSpec | undefined {
  const key = canonicalProviderBrand(provider);
  return Object.hasOwn(PROVIDER_ICONS, key) ? PROVIDER_ICONS[key] : undefined;
}

// A brand keeps its own name in every language. These are not brands but kinds
// of connection, so the learner reads them in the interface language.
const CONNECTION_KINDS_ZH: Readonly<Record<string, string>> = {
  "Custom": "自定义",
  "OpenAI Compatible": "自定义（兼容 OpenAI 的接口）",
  "Custom (OpenAI API)": "自定义（OpenAI 接口）",
  "Custom (OpenAI SDK)": "自定义（OpenAI SDK）",
  "Custom (Anthropic API)": "自定义（Anthropic 接口）",
  "Chat Completions (Custom)": "自定义（Chat Completions 接口）",
  "Async Task (Custom)": "自定义（异步任务接口）",
};

/** Provider names use the English public interface. */
export function formatProviderLabel(provider: string, label: string, language: string): string {
  if (language.startsWith("zh") && Object.hasOwn(CONNECTION_KINDS_ZH, label)) return CONNECTION_KINDS_ZH[label];
  const key = canonicalProviderBrand(provider);
  const brand = Object.hasOwn(PROVIDER_NAMES, key) ? PROVIDER_NAMES[key] : undefined;
  if (!brand) return label;
  const suffix = ` (${brand.name})`;
  const english = label.endsWith(suffix) ? label.slice(0, -suffix.length) : label;
  return english;
}

/** The name of the provider in a usage record, which keeps only its technical id. */
export function usageProviderName(provider: string, language: string): string {
  // Calls recorded before a connection was chosen carry the name of a program class.
  if (/^[A-Z]\w*Provider$/.test(provider)) return "";
  const kinds: Record<string, string> = { custom: "Custom", custom_anthropic: "Custom (Anthropic API)" };
  if (Object.hasOwn(kinds, provider)) return formatProviderLabel(provider, kinds[provider], language);
  const key = canonicalProviderBrand(provider);
  return Object.hasOwn(PROVIDER_NAMES, key) ? PROVIDER_NAMES[key].name : provider;
}

/** Enrich default account names while preserving names the user chose themselves. */
export function formatConfiguredProviderName(provider: string, name: string, language: string): string {
  const key = canonicalProviderBrand(provider);
  const brand = Object.hasOwn(PROVIDER_NAMES, key) ? PROVIDER_NAMES[key] : undefined;
  // A connection nobody named keeps the label of its kind.
  if (language.startsWith("zh") && Object.hasOwn(CONNECTION_KINDS_ZH, name)) return CONNECTION_KINDS_ZH[name];
  const english = formatProviderLabel(provider, name, "en");
  if (!brand?.labels.some(label => label.toLowerCase() === english.trim().toLowerCase())) return name;
  return formatProviderLabel(provider, english, language);
}
