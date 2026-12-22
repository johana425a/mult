import { render, waitFor } from "@testing-library/react";
import mermaid from "mermaid";
import { describe, expect, it, vi } from "vitest";
import { Mermaid } from "@/components/Mermaid";
import { prepareMermaid, repairMermaid } from "@/lib/mermaid-repair";

const readable = async (source: string) => {
  mermaid.initialize({ startOnLoad: false, securityLevel: "strict" });
  return mermaid.parse(source).then(
    () => true,
    () => false,
  );
};

/** What models write for a study diagram; Mermaid reads none of it as it is. */
const BROKEN: [string, string, string[]][] = [
  ["brackets in a label", "graph TD\n A[酶(ES)复合物] --> B[底物浓度 [S]]", ['A["酶(ES)复合物"]', 'B["底物浓度 [S]"]']],
  ["brackets on an arrow", "graph LR\n A -->|Km (低)| B --抑制 (竞争)--> C", ['|"Km (低)"|', '-- "抑制 (竞争)" -->']],
  ["brackets in every shape", "graph TD\n A(酶 (E)) --> B((底物 (S)))\n B --> C{是否(检查)} --> D[(库 (x))]", ['A("酶 (E)")', 'B(("底物 (S)"))']],
  ["a word the grammar keeps", "graph TD\n A[开始] --> end[结束]\n end --> class", ['node_1["结束"]', 'node_2["class"]']],
  ["words instead of a name", "graph TD\n 酶（活性） --> K⁺\n K⁺ --> 酶（活性）", ['node_1["酶（活性）"]', 'node_2["K⁺"]']],
  ["a title with brackets", "graph TD\n subgraph 细胞质 (胞浆)\n A[a] --> B\n end", ['subgraph node_1["细胞质 (胞浆)"]']],
  ["other arrows", "graph TD\n A[a] → B[b]\n B -> C[c]；", ['A["a"] --> B["b"]', 'B --> C["c"]']],
  ["a comment behind a line", "graph TD\n A[a] --> B[b] %% 说明", ['A["a"] --> B["b"]']],
  ["a colour in brackets", "graph TD\n A --> B\n style A fill:rgba(255, 0, 0, .5)", ["style A fill:#ff0000"]],
  ["a fence and a sentence", "如下图：\n```mermaid\ngraph TD\n A[a(b)] --> B\n```\n请看。", ['A["a(b)"]']],
  ["a statement on the first line", "graph TD A[a(b)]-->B", ["graph TD\n"]],
  ["a semicolon in a message", "sequenceDiagram\n A->>B: 结合; 形成 ES", ["结合#59; 形成 ES"]],
  ["percent signs in a pie", "pie\n title 占比\n 水：70%\n \"蛋白质\" : 30 %", ['"水" : 70', '"蛋白质" : 30']],
  ["Chinese axes", "quadrantChart\n x-axis 低 --> 高\n 酶A: [0.3, 0.6]", ['x-axis "低" --> "高"', '"酶A": [0.3, 0.6]']],
  ["two nodes at the left edge", "mindmap\n  root((酶))\n  类型\n    水解酶", ["    类型\n      水解酶"]],
];

describe("Mermaid as models write it", () => {
  it.each(BROKEN)("%s", async (_name, source, expected) => {
    expect(await readable(source)).toBe(false);
    const repaired = repairMermaid(source);
    for (const part of expected) expect(repaired).toContain(part);
    expect(await readable(repaired)).toBe(true);
  });

  it("keeps the words in front of a bracket in a mind map", async () => {
    // Mermaid accepts this and draws only the words inside the brackets.
    const prepared = prepareMermaid(
      "mindmap\n  root((酶))\n    Km (米氏常数)\n    kcat(催化常数)\n    CO2(二氧化碳)\n    n1[方框]\n    B((圆))",
    );
    expect(prepared).toContain("Km #40;米氏常数#41;");
    expect(prepared).toContain("kcat#40;催化常数#41;");
    expect(prepared).toContain("CO2#40;二氧化碳#41;");
    expect(prepared).toContain("n1[方框]");
    expect(prepared).toContain("B((圆))");
    expect(await readable(prepared)).toBe(true);
  });

  it("leaves a diagram that works as it is", () => {
    for (const source of [
      'graph TD\n A["酶(ES)"] --> B{Km > 5?}\n click A "https://example.org"',
      "flowchart LR\n subgraph 细胞\n A --> B\n end",
      "mindmap\n  root((酶))\n    类型\n      水解酶",
      "---\ntitle: 酶\n---\ngraph TD\n A --> B",
      "%%{init: {'theme':'dark'}}%%\ngraph TD\n A --> B",
      "没有图的文字",
    ])
      expect(prepareMermaid(source)).toBe(source);
  });

  it("does not invent a diagram out of a line it cannot read", () => {
    const line = "graph TD\n A[a]:文字 --> B[b]";
    expect(repairMermaid(line)).toBe(line);
  });
});

describe("the diagram on the page", () => {
  it("is drawn from the repaired source when the first try fails", async () => {
    const draw = vi.spyOn(mermaid, "render").mockImplementation(async (_id, source) => {
      if (source.includes('"')) return { svg: "<svg data-testid='ok'></svg>", diagramType: "flowchart" };
      throw new Error("Parse error on line 2");
    });
    const { container } = render(<Mermaid chart={"graph TD\n A[酶(E)] --> B"} />);
    await waitFor(() => expect(container.querySelector("[data-testid=ok]")).not.toBeNull(), {
      timeout: 3000,
    });
    expect(draw).toHaveBeenCalledTimes(2);
  });

  it("still shows the calm note when the repair does not help", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.spyOn(mermaid, "render").mockRejectedValue(new Error("Parse error"));
    const { container } = render(<Mermaid chart={"graph TD\n A[酶(E)] --> B"} />);
    await waitFor(
      () => expect(container.querySelector("[data-diagram-fallback]")).not.toBeNull(),
      { timeout: 3000 },
    );
    expect(container.textContent).toContain("A[酶(E)] --> B");
  });
});
