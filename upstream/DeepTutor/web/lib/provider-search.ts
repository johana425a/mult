import { canonicalProviderBrand } from "./provider-branding";

/** What people call a service when they look for it: its Chinese name, the company
 * and its best-known models. Used to search, never shown. Kept apart from the names, which every page loads. */
const PROVIDER_SEARCH_WORDS: Readonly<Record<string, string>> = {
  aihubmix: "推理时代 中转 聚合",
  aliyun: "阿里 阿里云 阿里巴巴 百炼 通义 千问",
  aliyun_iqs: "阿里 阿里云 阿里巴巴 搜索",
  anthropic: "claude 克劳德",
  azure_openai: "微软 microsoft gpt",
  baichuan: "百川 百川智能",
  baidu: "百度 百度搜索",
  bocha: "博查 博查搜索",
  brave: "搜索",
  byteplus: "字节 字节跳动 火山",
  byteplus_coding_plan: "字节 字节跳动 火山",
  codebuddy: "腾讯 腾讯云 代码助手",
  custom: "自定义 中转 代理 兼容 自建 其他",
  dashscope: "阿里 阿里云 阿里巴巴 百炼 通义 通义千问 千问 qwen 灵积",
  dashscope_intl: "阿里 阿里云 阿里巴巴 百炼 通义 通义千问 千问 国际",
  dashscope_us: "阿里 阿里云 阿里巴巴 百炼 通义 通义千问 千问 美国",
  deepseek: "深度求索",
  doubao: "豆包 字节 字节跳动 火山",
  gemini: "谷歌 google 双子座",
  github_copilot: "微软",
  google: "谷歌",
  hunyuan: "腾讯 混元 元宝",
  huggingface: "抱抱脸",
  jina: "极纳",
  llama_cpp: "本地",
  lm_studio: "本地",
  minimax: "稀宇 海螺 名之梦",
  minimax_anthropic: "稀宇 海螺 名之梦",
  minimax_cn: "稀宇 海螺 名之梦 国内",
  moonshot: "月之暗面 kimi",
  moonshot_global: "月之暗面 国际",
  nvidia_nim: "英伟达",
  ollama: "本地",
  openai: "gpt chatgpt",
  openai_codex: "chatgpt gpt",
  openrouter: "聚合 中转",
  ovms: "英特尔 intel 本地",
  qianfan: "百度 千帆 文心 文心一言 ernie 百度智能云",
  siliconflow: "硅基流动 硅基",
  siliconflow_global: "硅基流动 硅基 国际",
  stepfun: "阶跃 阶跃星辰",
  vllm: "本地",
  volcengine: "火山 火山引擎 火山方舟 方舟 豆包 doubao 字节 字节跳动 ark",
  volcengine_coding_plan: "火山 火山引擎 火山方舟 方舟 豆包 doubao 字节 字节跳动",
  volcengine_speech: "火山 火山引擎 豆包 语音 字节 字节跳动",
  xai: "grok 马斯克",
  xiaomi_mimo: "小米",
  zai_global: "智谱 智谱清言 国际",
  zhipu: "智谱 智谱清言 清言 glm chatglm bigmodel",
};

/** Whether a search finds a provider, by any name shown for it or used for it. */
export function providerMatches(query: string, provider: string, ...names: string[]): boolean {
  const wanted = query.trim().toLowerCase();
  if (!wanted) return true;
  const key = canonicalProviderBrand(provider);
  const words = Object.hasOwn(PROVIDER_SEARCH_WORDS, key) ? PROVIDER_SEARCH_WORDS[key] : "";
  const known = [...names, provider, words].join(" ").toLowerCase();
  // "火山 引擎" and "通义 千问" are typed with a space as often as without.
  return known.includes(wanted) || wanted.split(/\s+/).every(part => known.includes(part));
}
