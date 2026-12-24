import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { StreamEvent } from "@/features/chat/model/protocol";
import { StreamingStatus } from "@/features/chat/trace";
import { groupHasTraceSubstance } from "@/features/chat/trace/selectors";
import { initI18n } from "@/i18n/init";
import { PRODUCT_NAME } from "@/lib/product-brand";

initI18n("en");

describe("chat activity status", () => {
  it("keeps answer streaming inside the existing exploration surface", () => {
    const events = [
      {
        type: "content",
        stage: "responding",
        content: "Partial answer",
        timestamp: Date.now() / 1000,
      },
    ] as StreamEvent[];

    render(
      <StreamingStatus
        events={events}
        isStreaming
        content="Partial answer"
      />,
    );

    const status = screen.getByRole("status");
    expect(status).toHaveTextContent(`${PRODUCT_NAME} Exploring`);
    expect(status).not.toHaveTextContent("Responding");
  });

  it("keeps the row on a finished turn that produced only a trace", () => {
    // A turn can run tools and end without a user-facing answer (a rejected
    // capability finish, for one). The row is the only way to open that
    // trace, so hiding it makes the whole turn look like it never ran.
    const events = [
      {
        type: "tool_call",
        stage: "exploring",
        content: "",
        timestamp: Date.now() / 1000,
      },
    ] as StreamEvent[];

    render(
      <StreamingStatus
        events={events}
        isStreaming={false}
        content=""
        expandable
        expanded={false}
        onToggle={() => {}}
      />,
    );

    // Expandable rows render as the disclosure button rather than a status
    // region, and carry the settled label.
    expect(screen.getByRole("button")).toHaveTextContent("Done");
  });

  it("says that the materials are being read, for as long as they are", () => {
    const step = (call_state: string) =>
      ({
        type: "progress",
        source: "mastery",
        content: "",
        metadata: { trace_kind: "materials_reading", call_state },
        timestamp: Date.now() / 1000,
      }) as unknown as StreamEvent;
    const { rerender } = render(
      <StreamingStatus events={[step("running")]} isStreaming content="" />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Reading your materials…");
    rerender(
      <StreamingStatus events={[step("running"), step("complete")]} isStreaming content="" />,
    );
    expect(screen.getByRole("status")).not.toHaveTextContent("Reading your materials…");
  });

  it("tells recognizing a scan from reading, and repeats neither in the step", () => {
    const step = (metadata: Record<string, unknown>) =>
      ({
        type: "progress",
        source: "mastery",
        content: "Reading the materials",
        metadata: { trace_kind: "materials_reading", call_id: "c1", call_state: "running", ...metadata },
        timestamp: Date.now() / 1000,
      }) as unknown as StreamEvent;
    const scan = step({ units_read: 40, unit_count: 300, recognizing: true });
    const { rerender } = render(<StreamingStatus events={[scan]} isStreaming content="" />);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Recognizing the text of your materials… 40 of 300 pages",
    );
    const read = step({ units_read: 30, unit_count: 60 });
    rerender(<StreamingStatus events={[scan, read]} isStreaming content="" />);
    expect(screen.getByRole("status")).toHaveTextContent("Reading your materials… 30 of 60 pages");
    expect(groupHasTraceSubstance([scan, read])).toBe(false);
  });

  it("shows the opaque reasoning-progress status until action starts", () => {
    const events = [
      {
        type: "progress",
        source: "chat",
        stage: "responding",
        content: "The model is still reasoning; it has not produced an answer or tool action yet.",
        metadata: {
          trace_kind: "reasoning_progress",
          call_id: "call-1",
          reasoning_chars: 120,
          elapsed_s: 15,
        },
        timestamp: Date.now() / 1000,
      },
    ] as StreamEvent[];

    const { rerender } = render(
      <StreamingStatus events={events} isStreaming content="" />,
    );

    expect(screen.getByRole("status")).toHaveTextContent(
      "Still reasoning before acting",
    );

    rerender(
      <StreamingStatus
        events={[
          ...events,
          {
            type: "content",
            source: "chat",
            stage: "responding",
            content: "Acting now",
            timestamp: Date.now() / 1000,
          },
        ] as StreamEvent[]}
        isStreaming
        content="Acting now"
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(`${PRODUCT_NAME} Exploring`);
  });

  it("explains a long silence of the model, but not a long answer or a running tool", () => {
    const at = (type: string, secondsAgo: number) => ({
      type, source: "chat", stage: "responding", content: "", metadata: {},
      timestamp: Date.now() / 1000 - secondsAgo,
    });
    const show = (...events: unknown[]) =>
      <StreamingStatus events={events as StreamEvent[]} isStreaming content="" />;
    const { rerender } = render(show(at("progress", 20)));
    const status = screen.getByRole("status");
    expect(status).not.toHaveTextContent("slower than usual");
    rerender(show(at("progress", 60)));
    expect(status).toHaveTextContent("The model is slower than usual");
    for (const type of ["content", "thinking", "tool_call"]) {
      rerender(show(at("progress", 90), at(type, 60)));
      expect(status).not.toHaveTextContent("slower than usual");
    }
  });

  it("counts down while a service makes the answer wait", () => {
    const waited = (secondsAgo: number, limited: boolean) => ({
      type: "progress", source: "chat", stage: "responding", content: "",
      metadata: { trace_kind: "service_wait", seconds: 30, limited },
      timestamp: Date.now() / 1000 - secondsAgo,
    });
    const show = (...events: unknown[]) =>
      <StreamingStatus events={events as StreamEvent[]} isStreaming content="" />;
    const { rerender } = render(show(waited(10, true)));
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent(/limiting requests\. Continuing in (19|20|21) seconds/);
    rerender(show(waited(10, false)));
    expect(status).toHaveTextContent(/did not answer\. Trying again in (19|20|21) seconds/);
    // The wait is no slowness of the model, which was asked again only after it.
    rerender(show(waited(50, true)));
    expect(status).not.toHaveTextContent(/limiting|slower/);
    rerender(show(waited(80, true)));
    expect(status).toHaveTextContent("The model is slower than usual");
    rerender(show(waited(10, true), { ...waited(1, true), type: "content", content: "Hello", metadata: {} }));
    expect(status).not.toHaveTextContent("limiting requests");
  });

  it("does not call the model slow while one of its tools is at work", () => {
    const at = (type: string, secondsAgo: number, call_id: string, metadata = {}) => ({
      type, source: "chat", stage: "executing", content: "",
      metadata: { call_id, ...metadata }, timestamp: Date.now() / 1000 - secondsAgo,
    });
    const show = (...events: unknown[]) =>
      <StreamingStatus events={events as StreamEvent[]} isStreaming content="" />;
    const called = [
      at("tool_call", 100, "a"), at("tool_call", 100, "b"),
      at("progress", 99, "a", { trace_kind: "call_status", call_state: "running" }),
      at("progress", 99, "b", { trace_kind: "call_status", call_state: "running" }),
    ];
    const { rerender } = render(show(...called));
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Tool Calling");
    const one = [...called, at("tool_result", 60, "a")];
    rerender(show(...one));
    expect(status).toHaveTextContent("Tool Calling");
    // Both are back, and now it is the model that takes its time.
    rerender(show(...one, at("tool_result", 50, "b")));
    expect(status).toHaveTextContent("The model is slower than usual");
  });

  it("says that a long conversation is being condensed, until that is done", () => {
    const step = (metadata: Record<string, unknown>) => ({
      type: "progress", source: "chat", stage: "responding", content: "",
      metadata: { trace_kind: "context_condensing", ...metadata },
      timestamp: Date.now() / 1000,
    });
    const condensing = [step({ call_state: "running" })] as StreamEvent[];
    const { rerender } = render(<StreamingStatus events={condensing} isStreaming content="" />);
    expect(screen.getByRole("status")).toHaveTextContent("Condensing the earlier conversation");
    rerender(<StreamingStatus
      events={[...condensing, step({ call_state: "complete" })] as StreamEvent[]} isStreaming content="" />);
    expect(screen.getByRole("status")).not.toHaveTextContent("Condensing");
  });

  it.each([
    { type: "done", metadata: { status: "failed" } },
    { type: "error", metadata: { turn_terminal: true, status: "failed" } },
  ])("preserves failed status after reopening a terminal $type", (terminal) => {
    render(<StreamingStatus events={[{
      ...terminal, source: "chat", stage: "responding", content: "",
      timestamp: Date.now() / 1000,
    }] as StreamEvent[]} isStreaming={false} content="The request failed." />);
    expect(screen.getByRole("status")).toHaveTextContent("Generation failed");
    expect(screen.getByRole("status")).not.toHaveTextContent("Done");
  });

  it.each(["done", "error"])("preserves cancellation from terminal %s", (type) => {
    render(<StreamingStatus events={[{
      type, source: "chat", stage: "responding", content: "",
      metadata: { turn_terminal: true, status: "cancelled" },
      timestamp: Date.now() / 1000,
    }] as StreamEvent[]} isStreaming={false} content="Partial answer" />);
    expect(screen.getByRole("status")).toHaveTextContent("Stopped");
    expect(screen.getByRole("status")).not.toHaveTextContent("Done");
  });

  it("uses the latest completion after a recovered tool error", () => {
    const events = [
      { type: "error", metadata: { status: "failed" } },
      { type: "done", metadata: { status: "completed" } },
    ].map((e, index) => ({ ...e, source: "chat", stage: "responding", content: "",
      timestamp: Date.now() / 1000 + index })) as StreamEvent[];
    render(<StreamingStatus events={events} isStreaming={false} content="Recovered answer" />);
    expect(screen.getByRole("status")).toHaveTextContent("Done");
    expect(screen.getByRole("status")).not.toHaveTextContent("Generation failed");
  });

  it("does not turn a nonterminal tool error into a failed answer", () => {
    render(<StreamingStatus events={[{
      type: "error", source: "tool", stage: "exploring", content: "Tool unavailable",
      metadata: { status: "failed" }, timestamp: Date.now() / 1000,
    }] as StreamEvent[]} isStreaming={false} content="Answered using another tool" />);
    expect(screen.getByRole("status")).toHaveTextContent("Done");
  });

  it("shows live activity when resuming after an earlier terminal event", () => {
    render(<StreamingStatus events={[{
      type: "done", source: "chat", stage: "responding", content: "",
      metadata: { status: "failed" }, timestamp: Date.now() / 1000,
    }, {
      type: "content", source: "chat", stage: "responding", content: "Retrying",
      timestamp: Date.now() / 1000 + 1,
    }] as StreamEvent[]} isStreaming content="Retrying" />);
    expect(screen.getByRole("status")).toHaveTextContent(`${PRODUCT_NAME} Exploring`);
    expect(screen.getByRole("status")).not.toHaveTextContent("Generation failed");
  });
});
