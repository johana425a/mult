"use client";

import { useSyncExternalStore } from "react";

import { apiFetch, apiUrl } from "@/lib/api";
import {
  DEFAULT_MAX_ATTACHMENT_BYTES,
  DEFAULT_MAX_TOTAL_ATTACHMENT_BYTES,
} from "@/lib/doc-attachments";

/**
 * Runtime chat-attachment limits.
 *
 * The caps live in `data/user/settings/system.json` (editable at
 * /settings#attachments) and are enforced server-side on every message; the
 * composer mirrors them client-side so oversized picks are rejected before a
 * pointless upload. Defaults apply until the fetch resolves — they match the
 * backend defaults, so a pre-hydration pick is never gated more loosely than
 * the server would allow.
 */
export interface AttachmentLimits {
  /** Per-file cap, bytes. */
  maxFileBytes: number;
  /** Per-message total cap, bytes. */
  maxTotalBytes: number;
}

export const DEFAULT_ATTACHMENT_LIMITS: AttachmentLimits = {
  maxFileBytes: DEFAULT_MAX_ATTACHMENT_BYTES,
  maxTotalBytes: DEFAULT_MAX_TOTAL_ATTACHMENT_BYTES,
};

/** What `/api/settings/chat-attachments` calls `effective`. */
interface EffectiveLimits {
  max_file_bytes?: number;
  max_total_bytes?: number;
}

// Several composers (home chat, book panel, quiz follow-up, partners) mount
// at once; share one fetch and listen for changes while any are open.
let cached: AttachmentLimits | null = null;
let inflight: AbortController | null = null;
let channel: BroadcastChannel | null = null;
const readers = new Set<() => void>();

function openChannel(): BroadcastChannel | null {
  try {
    return new window.BroadcastChannel("deepsteam:attachment-limits");
  } catch {
    // Restricted contexts can still revalidate on focus.
    return null;
  }
}

function updateLimits(effective?: EffectiveLimits | null): void {
  const fileBytes = Number(effective?.max_file_bytes);
  const totalBytes = Number(effective?.max_total_bytes);
  if (!Number.isFinite(fileBytes) || fileBytes <= 0) return;
  const total = Number.isFinite(totalBytes) && totalBytes >= fileBytes ? totalBytes : fileBytes;
  if (cached?.maxFileBytes === fileBytes && cached.maxTotalBytes === total) return;
  cached = { maxFileBytes: fileBytes, maxTotalBytes: total };
  readers.forEach((changed) => changed());
}

/** Only a successful settings write notifies other tabs. They read their own policy. */
export function keepAttachmentLimits(effective?: EffectiveLimits | null): void {
  inflight?.abort();
  inflight = null;
  updateLimits(effective);
  const sender = channel ?? openChannel();
  sender?.postMessage(null);
  if (sender !== channel) sender?.close();
}

async function refreshLimits(): Promise<void> {
  inflight?.abort();
  const request = new AbortController();
  inflight = request;
  try {
    const response = await apiFetch(apiUrl("/api/settings/chat-attachments"), {
      cache: "no-store",
      signal: request.signal,
    });
    if (!response.ok) return;
    const data = await response.json();
    if (inflight === request) updateLimits(data?.effective);
  } catch {
    // Keep the last known limits if the service is unavailable.
  } finally {
    if (inflight === request) inflight = null;
  }
}

function checkLimits(): void {
  if (!inflight) void refreshLimits();
}

function subscribe(changed: () => void): () => void {
  readers.add(changed);
  if (readers.size === 1) {
    channel = openChannel();
    if (channel) channel.onmessage = refreshLimits;
    window.addEventListener("focus", checkLimits);
    window.addEventListener("pageshow", checkLimits);
    checkLimits();
  }
  return () => {
    readers.delete(changed);
    if (!readers.size) {
      channel?.close();
      channel = null;
      window.removeEventListener("focus", checkLimits);
      window.removeEventListener("pageshow", checkLimits);
    }
  };
}

const present = (): AttachmentLimits => cached ?? DEFAULT_ATTACHMENT_LIMITS;
const beforeHydration = (): AttachmentLimits => DEFAULT_ATTACHMENT_LIMITS;

/**
 * Effective attachment limits for composer gating. Returns the built-in
 * defaults synchronously, then re-renders once the backend policy arrives.
 */
export function useAttachmentLimits(): AttachmentLimits {
  return useSyncExternalStore(subscribe, present, beforeHydration);
}
