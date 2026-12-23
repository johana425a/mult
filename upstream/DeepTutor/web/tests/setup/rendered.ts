import "@testing-library/jest-dom/vitest";
import { cleanup, configure, getConfig } from "@testing-library/react";
// @ts-expect-error -- react-dom's own scheduler, which ships without types
import { unstable_IdlePriority, unstable_scheduleCallback } from "scheduler";
import { afterEach, beforeEach, vi } from "vitest";

import { registerLanguageCatalogs } from "@/i18n/init";
import enApp from "@/locales/en/app.json";
import enStandalone from "@/locales/en/standalone.json";
import zhApp from "@/locales/zh/app.json";
import zhStandalone from "@/locales/zh/standalone.json";

// The app loads catalogs as lazy chunks. Rendered tests register them up
// front so `initI18n` translates on the first synchronous render.
registerLanguageCatalogs("en", { app: enApp, deepsteam: enStandalone });
registerLanguageCatalogs("zh", { app: zhApp, deepsteam: zhStandalone });

Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", {
  configurable: true,
  value: true,
  writable: true,
});

/**
 * `waitFor` and `findBy…` answer as soon as the page looks right. On a slow
 * computer React has not run the effects of that page yet: a click then finds
 * no listener, and what the effects set later counts as an update outside
 * `act`. So the answer waits until React has nothing left to do.
 */
const waitForPage = getConfig().asyncWrapper;
configure({
  asyncWrapper: (wait) =>
    waitForPage(async () => {
      const found = await wait();
      await new Promise<void>((resolve) => {
        unstable_scheduleCallback(unstable_IdlePriority, () => resolve());
      });
      return found;
    }),
});

class MemoryStorage implements Storage {
  private values = new Map<string, string>();

  get length(): number {
    return this.values.size;
  }

  clear(): void {
    this.values.clear();
  }

  getItem(key: string): string | null {
    return this.values.get(key) ?? null;
  }

  key(index: number): string | null {
    return [...this.values.keys()][index] ?? null;
  }

  removeItem(key: string): void {
    this.values.delete(key);
  }

  setItem(key: string, value: string): void {
    this.values.set(key, String(value));
  }
}

// Node 25 exposes an incomplete experimental localStorage object unless a
// backing file is configured. Install deterministic in-memory storage so the
// rendered harness behaves the same on supported CI Node 22 and local Node.
Object.defineProperty(globalThis, "localStorage", {
  configurable: true,
  value: new MemoryStorage(),
});
Object.defineProperty(globalThis, "sessionStorage", {
  configurable: true,
  value: new MemoryStorage(),
});

Object.defineProperty(window, "matchMedia", {
  configurable: true,
  value: vi.fn((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(() => false),
  })),
});

// jsdom intentionally leaves canvas rendering unimplemented and logs an error
// every time a component probes for a 2D context. Tests that need drawing
// provide their own mock; the shared default keeps unrelated render tests quiet.
Object.defineProperty(HTMLCanvasElement.prototype, "getContext", {
  configurable: true,
  value: vi.fn(() => null),
});

const originalConsoleError = console.error;
const actWarning =
  /(?:not wrapped in act|testing environment is not configured to support act)/i;
/** Two siblings with one key leave stale copies of a component on the page. */
const sharedKeyWarning = /two children with the same key/i;

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation((...args: unknown[]) => {
    const message = args.map(String).join(" ");
    if (actWarning.test(message)) {
      throw new Error(`Unexpected React act warning: ${message}`);
    }
    if (sharedKeyWarning.test(message)) {
      throw new Error(`Siblings share a React key: ${message}`);
    }
    originalConsoleError(...args);
  });
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
  vi.restoreAllMocks();
});
