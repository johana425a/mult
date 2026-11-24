import { describe, expect, it } from "vitest";
import { buildDiagnosticReport, groupToolRuns } from "../components/common/DiagnosticReporter";

describe("buildDiagnosticReport", () => {
  it("extracts session and workspace from the URL", () => {
    const report = buildDiagnosticReport({
      url: "http://127.0.0.1:3792/learning/mastery/topic_x/sessions/unified_123?dt_workspace=ws_9",
      userAgent: "ua",
      viewport: "1440x900",
      description: "  题卡没有出现  ",
      consoleErrors: ["one", "two"],
      now: new Date("2026-11-24T12:00:00Z"),
    });
    expect(report.sessionId).toBe("unified_123");
    expect(report.workspaceId).toBe("ws_9");
    expect(report.path).toBe("/learning/mastery/topic_x/sessions/unified_123");
    expect(report.description).toBe("题卡没有出现");
    expect(report.consoleErrors).toEqual(["one", "two"]);
    expect(report.createdAt).toBe("2026-11-24T12:00:00.000Z");
  });

  it("keeps tool order and repeats", () => {
    expect(groupToolRuns(["a", "a", "b", "a"])).toEqual([
      { name: "a", count: 2 },
      { name: "b", count: 1 },
      { name: "a", count: 1 },
    ]);
  });

  it("falls back to the tab's active session", () => {
    const report = buildDiagnosticReport({
      url: "http://127.0.0.1:3792/space?dt_workspace=ws_7",
      storedSessionId: "unified_stored",
    });
    expect(report.sessionId).toBe("unified_stored");
  });

  it("extracts session from the plain chat route", () => {
    const report = buildDiagnosticReport({
      url: "http://127.0.0.1:3792/chat/unified_456?dt_workspace=ws_7",
    });
    expect(report.sessionId).toBe("unified_456");
    expect(report.workspaceId).toBe("ws_7");
  });
});
