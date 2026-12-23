import { PRODUCT_NAME } from "@/lib/product-brand";

const FENCE = "```";

const ENGLISH = `# ${PRODUCT_NAME} Co-Writer

> ${PRODUCT_NAME}'s built-in writing canvas for notes, reports, tutorials, and AI-assisted drafts.

### Features

- Support Standard Markdown / CommonMark / GFM for everyday writing
- Real-time preview for headings, tables, code, math, flowchart, and sequence diagrams
- AI editing workflows for rewrite, shorten, and expand
- HTML tag decoding for tags like <sub>, <sup>, <abbr>, and <mark>
- A practical starter draft for ${PRODUCT_NAME} product docs and learning content

## Headers (Underline)

${PRODUCT_NAME} Learning Note
=============

${PRODUCT_NAME} Study Outline
-------------

### Characters

----

~~Deprecated behavior~~ <s>Legacy formatting path</s>
*Italic* _Italic_
**Emphasis** __Emphasis__
***Emphasis Italic*** ___Emphasis Italic___

Superscript: X<sup>2</sup>, Subscript: O<sub>2</sub>

**Abbreviation(link HTML abbr tag)**

The <abbr title="Large Language Model">LLM</abbr> layer powers ${PRODUCT_NAME} while the <abbr title="Retrieval Augmented Generation">RAG</abbr> layer provides grounded knowledge support.

### Blockquotes

> ${PRODUCT_NAME} helps students turn questions into structured understanding.
>
> "Learn deeply, write clearly.", [${PRODUCT_NAME}](#deeptutor-co-writer)

### Links

[${PRODUCT_NAME} Co-Writer](#deeptutor-co-writer "co-writer section")

[${PRODUCT_NAME} Learning Note](#deeptutor-learning-note)

[${PRODUCT_NAME} Website](https://deeptutor.info)

[Reference link][deeptutor-doc]

[deeptutor-doc]: #deeptutor-learning-note

### Code Blocks

#### Inline code

\`deeptutor chat --once "Summarize this section"\`

#### Code Blocks (Indented style)

    from deeptutor.runtime.orchestrator import ChatOrchestrator
    orchestrator = ChatOrchestrator()
    print("${PRODUCT_NAME} is ready.")

#### Python

${FENCE}python
from deeptutor.runtime.orchestrator import ChatOrchestrator
from deeptutor.core.context import UnifiedContext


async def run_demo() -> str:
    orchestrator = ChatOrchestrator()
    context = UnifiedContext(
        user_query="Explain Newton's second law",
        capability="chat",
    )
    result = await orchestrator.run(context)
    return result.get("response", "")
${FENCE}

#### JSON config

${FENCE}json
{
  "app_name": "${PRODUCT_NAME}",
  "default_capability": "chat",
  "enabled_tools": ["rag", "web_search", "exec", "reason"],
  "ui": {
    "co_writer_template": true
  }
}
${FENCE}

#### HTML code

${FENCE}html
<section class="deeptutor-card">
  <h1>${PRODUCT_NAME}</h1>
  <p>Write, revise, and organize learning content with AI.</p>
</section>
${FENCE}

### Images

![](/logo-ver2.png)

> ${PRODUCT_NAME} brand mark used inside the co-writer template.

### Lists

- ${PRODUCT_NAME} Chat
- ${PRODUCT_NAME} Co-Writer
- ${PRODUCT_NAME} Research

1. Draft a concept note
2. Ask AI to refine it
3. Export the polished markdown

### Tables

Feature       | Description
------------- | -------------
Co-Writer     | Draft and refine Markdown content
Chat          | Ask questions and iterate ideas
Research      | Build structured multi-step reports

| Capability    | Primary Use Case                     |
| ------------- | ------------------------------------ |
| \`chat\`       | General tutoring and guidance        |
| \`deep_solve\` | Structured problem solving           |
| \`deep_question\` | Question generation and validation |

### Markdown extras

- [x] Draft a ${PRODUCT_NAME} product note
- [x] Add references and structure
- [ ] Polish the final explanation
  - [ ] Check headings
  - [ ] Check citations

### TeX (LaTeX)

$$ E=mc^2 $$

Inline $$E=mc^2$$ appears in physics notes, and Inline $$a^2+b^2=c^2$$ appears in geometry notes.

$$\\sqrt{3x-1}+(1+x)^2$$

$$ \\sin(\\alpha)^{\\theta}=\\sum_{i=0}^{n}(x^i + \\cos(f))$$

### FlowChart

${FENCE}flow
st=>start: Student asks a question
op=>operation: ${PRODUCT_NAME} analyzes intent
cond=>condition: Need deep workflow?
chat=>operation: Answer with chat capability
solve=>operation: Route to deep solve
e=>end: Return structured response

st->op->cond
cond(no)->chat
cond(yes)->solve
chat->e
solve->e
${FENCE}

### Sequence Diagram

${FENCE}seq
Student->${PRODUCT_NAME}: Ask for help
${PRODUCT_NAME}->KnowledgeBase: Load context
Note right of ${PRODUCT_NAME}: Collect memory\\nand relevant knowledge
${PRODUCT_NAME}-->Student: Return guided response
Student->>${PRODUCT_NAME}: Request rewrite in co-writer
${FENCE}

### End
`;

const CHINESE = `# 智能写作示例

> 这是一份示例草稿，用来看看这里能写什么。左边写，右边马上看到效果。放心改，改错了可以撤销。

## 一、文字

一段普通的话里可以有**加粗**、*斜体*、~~删掉的字~~和 \`代码\`。

上标和下标这样写：Ca<sup>2+</sup>、H<sub>2</sub>O。

> 引用别人的话，前面加一个大于号。
>
> “酶能加快反应，但不改变反应的平衡点。”

## 二、列表

- 一个要点
  - 往里缩两格，就是下一级
- 另一个要点

1. 先列提纲
2. 再补例子
3. 最后通读一遍

- [x] 整理课堂笔记
- [ ] 补两道例题
- [ ] 核对引用的页码

## 三、表格

| 抑制类型 | K<sub>m</sub> | V<sub>max</sub> |
| --- | --- | --- |
| 竞争性抑制 | 增大 | 不变 |
| 非竞争性抑制 | 不变 | 减小 |
| 反竞争性抑制 | 减小 | 减小 |

## 四、公式

写在一行里：当 $[S] = K_m$ 时，$v = V_{\\max}/2$。

单独占一行：

$$
v = \\frac{V_{\\max}[S]}{K_m + [S]}
$$

## 五、代码

${FENCE}python
def velocity(s, vmax, km):
    """米氏方程：底物浓度为 s 时的反应速度"""
    return vmax * s / (km + s)


print(velocity(s=5, vmax=100, km=5))  # 50.0
${FENCE}

## 六、流程图

${FENCE}mermaid
flowchart TD
    A[读一节教材] --> B{合上书能讲清楚吗}
    B -->|能| C[做两道题]
    B -->|不能| D[重读没讲清的地方]
    D --> B
    C --> E[把做错的记进笔记]
${FENCE}

## 七、让 AI 帮忙改

选中一段文字，就可以让 AI 重写、精简或扩写，也可以写下你的要求。改完不满意，撤销就能回到原来的样子。
`;

/** The draft that "From template" begins with, in the language of the page. */
export function coWriterSample(language: string | undefined): string {
  return language?.toLowerCase().startsWith("zh") ? CHINESE : ENGLISH;
}
