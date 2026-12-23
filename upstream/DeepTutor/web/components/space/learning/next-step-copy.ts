type LocalizedCopy = { zh: string; en: string };

export const TEACH_FIRST_PROFILE_LABEL: LocalizedCopy = {
  zh: "先讲解，再检查理解",
  en: "Teach first, then check understanding",
};

export const NEXT_LABELS: Record<string, LocalizedCopy> = {
  chapter_test: {
    zh: "回答一道本章的题，通过后完成这一章",
    en: "Answer one question on this module to finish it",
  },
  probe: {
    zh: "先用一道探查题看看你是否已经掌握",
    en: "Start with a probe and test out if you already know it",
  },
  teach: {
    zh: "先讲解这个知识点，再检查你是否理解",
    en: "Learn this knowledge point before checking understanding",
  },
  // One point is held on to: after a mistake, or because the tutor is on it.
  learn: {
    zh: "先把这个知识点学完，再往下走",
    en: "Finish this knowledge point before moving on",
  },
  practice: {
    zh: "再练几道，稳定答对就算学会",
    en: "Practice until you answer reliably",
  },
  assess: {
    zh: "用自己的话讲清楚这个概念",
    en: "Explain this clearly in your own words",
  },
  review: { zh: "复习一下，看看还记得多少", en: "See how much of it you still remember" },
  answer_pending: {
    zh: "完成导师正在等待的回答",
    en: "Complete the answer your tutor is waiting for",
  },
  complete: {
    zh: "大纲里的知识点都学会了",
    en: "You have learned everything in this outline",
  },
};

export const NEXT_CTA_LABELS: Record<string, LocalizedCopy> = {
  chapter_test: { zh: "开始章节测试", en: "Start the chapter test" },
  teach: { zh: "开始学习这个知识点", en: "Learn this knowledge point" },
  review: { zh: "开始本次复习", en: "Start this review" },
  answer_pending: {
    zh: "回到原会话作答",
    en: "Answer in the original session",
  },
  complete: { zh: "继续自由探索", en: "Keep exploring" },
};
