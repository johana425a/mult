import { useCallback, useEffect, useLayoutEffect, useRef } from "react";
import type { ComposerInputHandle } from "@/components/chat/home/ComposerInput";
import {
  conversationDraftPath,
  heldDrafts,
  isEmptyDraft,
  readWorkspaceDraft,
  saveWorkspaceDraft,
  type DraftChoices,
  type WorkspaceDraft,
} from "@/lib/workspace-drafts";
import { activeWorkspaceId } from "@/lib/workspace-scope";

/** How long the box is still before its text is stored. */
const SAVE_AFTER_MS = 400;

const NOTHING: WorkspaceDraft = { text: "", attachments: [] };
const under = (stored: WorkspaceDraft, typed: WorkspaceDraft): WorkspaceDraft => ({
  text: [stored.text, typed.text].filter(Boolean).join("\n"),
  attachments: [...stored.attachments, ...typed.attachments],
  choices: typed.choices && stored.choices
    ? { ...stored.choices, ...typed.choices }
    : (typed.choices ?? stored.choices),
});

/**
 * Keeps what the learner has not sent yet.
 *
 * It belongs to the conversation, so it is there again after a look at another
 * one, after a reload, and when the page under the composer is replaced: the
 * first message of a chat moves it from `/chat` to `/chat/<id>`, and the learner
 * may already be typing the next one. A composer without a conversation keeps
 * it for its page.
 */
export function useComposerDraft({
  conversationId,
  inputHandleRef,
  textareaRef,
  attachments,
  onAddFiles,
  choices,
  onRestoreChoices,
}: {
  conversationId?: string | null;
  inputHandleRef: React.RefObject<ComposerInputHandle | null>;
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
  attachments: WorkspaceDraft["attachments"];
  onAddFiles: (files: File[]) => void;
  /** What else belongs to the message; see useDraftChoices. */
  choices?: DraftChoices;
  onRestoreChoices?: (choices: DraftChoices) => void;
}): { draftChanged: () => void; draftSent: () => void } {
  const conversationRef = useRef(conversationId || null);
  const pageRef = useRef<[workspaceId: string, pathname: string] | null>(null);
  const attachmentsRef = useRef(attachments);
  // Files of a restored draft that the composer is still reading.
  const arrivingRef = useRef<WorkspaceDraft["attachments"]>([]);
  const addFilesRef = useRef(onAddFiles);
  const choicesRef = useRef(choices);
  const restoreChoicesRef = useRef(onRestoreChoices);
  // A send empties the stored draft; what stays in the box is stored again.
  const sentRef = useRef(false);
  const mountedRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // The stored draft: on its way, in the box (or found to be none), or unread.
  const storedRef = useRef<Promise<WorkspaceDraft | undefined>>(Promise.resolve(undefined));
  const inBoxRef = useRef(false);
  const readFailedRef = useRef(false);
  // Read a second time at most once, so a retried save merges the original
  // stored draft instead of appending the composer to itself.
  const rereadRef = useRef<WorkspaceDraft | null>(null);

  const collect = useCallback(
    (): WorkspaceDraft => ({
      text: inputHandleRef.current?.getValue() || "",
      attachments: [...attachmentsRef.current, ...arrivingRef.current].map(
        ({ filename, base64, mimeType }) => ({ filename, base64, mimeType }),
      ),
      choices: choicesRef.current,
    }),
    [inputHandleRef],
  );

  const place = useCallback((): [workspaceId: string, pathname: string] => {
    if (conversationRef.current) return ["", conversationDraftPath(conversationRef.current)];
    return pageRef.current ?? [activeWorkspaceId(), window.location.pathname];
  }, []);

  const hold = useCallback((draft: WorkspaceDraft, focused: boolean) => {
    if (!conversationRef.current) return;
    if (isEmptyDraft(draft) && !focused) heldDrafts.delete(conversationRef.current);
    else heldDrafts.set(conversationRef.current, { ...draft, focused, storedToo: !inBoxRef.current });
  }, []);

  const save = useCallback(async (): Promise<void> => {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
    const at = place();
    let draft = collect();
    let stored: WorkspaceDraft | undefined;
    if (!readFailedRef.current) {
      try {
        stored = await storedRef.current;
      } catch {
        readFailedRef.current = true;
      }
      if (mountedRef.current) draft = collect();
    }
    if (readFailedRef.current) {
      // The stored draft never made it into the box, so saving the box as it
      // is could clobber it. If even the second read fails, the caller hears
      // of it instead of losing the new input.
      if (isEmptyDraft(draft)) return;
      rereadRef.current ??= (await readWorkspaceDraft(...at)) ?? NOTHING;
      await saveWorkspaceDraft(under(rereadRef.current, draft), ...at);
      return;
    }
    if (!inBoxRef.current) draft = under(stored ?? NOTHING, draft);
    await saveWorkspaceDraft(draft, ...at);
  }, [collect, place]);

  const saveSoon = useCallback(() => {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => void save().catch(() => {}), SAVE_AFTER_MS);
  }, [save]);

  const draftChanged = useCallback(() => {
    hold(collect(), false);
    saveSoon();
  }, [collect, hold, saveSoon]);

  const draftSent = useCallback(() => {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
    arrivingRef.current = [];
    sentRef.current = true;
    hold(NOTHING, false);
    // A stored draft that could not be read was not sent either.
    if (readFailedRef.current && !rereadRef.current) return;
    void saveWorkspaceDraft(rereadRef.current ?? NOTHING, ...place()).catch(() => {});
  }, [hold, place]);

  const restore = useCallback(() => {
    const put = (draft: WorkspaceDraft, alreadyThere: WorkspaceDraft["attachments"] = []) => {
      inBoxRef.current = true;
      if (draft.text) {
        const current = inputHandleRef.current?.getValue() || "";
        // The last save of the composer before this one may be in it already.
        const whole = !current || `\n${draft.text}`.endsWith(`\n${current}`);
        inputHandleRef.current?.setValue(whole ? draft.text : `${draft.text}\n${current}`);
      }
      if (draft.choices) restoreChoicesRef.current?.(draft.choices);
      const arriving = draft.attachments.filter(
        (item) => item.base64 && !alreadyThere.some((there) => there.base64 === item.base64),
      );
      if (!arriving.length) return;
      arrivingRef.current = [...arrivingRef.current, ...arriving];
      addFilesRef.current(
        arriving.map((item) => {
          const bytes = Uint8Array.from(atob(item.base64!), (char) => char.charCodeAt(0));
          return new File([bytes], item.filename, {
            type: item.mimeType || "application/octet-stream",
          });
        }),
      );
    };
    const held = conversationRef.current ? heldDrafts.get(conversationRef.current) : undefined;
    if (held) {
      // The composer before this one was replaced between two keys, or the
      // learner came back. The database would answer after the next key.
      storedRef.current = Promise.resolve(undefined);
      put(held);
      if (held.focused) textareaRef.current?.focus();
      if (!held.storedToo) return;
      inBoxRef.current = false;
    }
    const stored = readWorkspaceDraft(...place());
    storedRef.current = stored;
    stored.then(
      (draft) => {
        if (mountedRef.current && storedRef.current === stored && !inBoxRef.current)
          put(draft ?? NOTHING, held?.attachments);
      },
      (error) => {
        if (!mountedRef.current || storedRef.current !== stored) return;
        readFailedRef.current = true;
        console.warn(
          "[ChatComposer] workspace draft restore failed; keeping the stored draft untouched",
          error,
        );
      },
    );
  }, [inputHandleRef, place, textareaRef]);

  useEffect(() => {
    addFilesRef.current = onAddFiles;
    restoreChoicesRef.current = onRestoreChoices;
  }, [onAddFiles, onRestoreChoices]);
  // After every render: the page takes away what it does not send again.
  useEffect(() => {
    const sent = sentRef.current;
    sentRef.current = false;
    if (!sent && attachmentsRef.current === attachments && choicesRef.current === choices) return;
    if (attachmentsRef.current !== attachments) {
      attachmentsRef.current = attachments;
      arrivingRef.current = arrivingRef.current.filter(
        (item) => !attachments.some((there) => there.filename === item.filename),
      );
    }
    choicesRef.current = choices;
    draftChanged();
  });

  useLayoutEffect(() => {
    pageRef.current ??= [activeWorkspaceId(), window.location.pathname];
    mountedRef.current = true;
    const textarea = textareaRef.current;
    if (!inBoxRef.current) restore();
    const saveNow = () => void save().catch(() => {});
    const beforeSwitch = (event: Event) => {
      (event as CustomEvent<Promise<void>[]>).detail.push(save());
    };
    window.addEventListener("deeptutor:before-workspace-switch", beforeSwitch);
    window.addEventListener("pagehide", saveNow);
    return () => {
      window.removeEventListener("deeptutor:before-workspace-switch", beforeSwitch);
      window.removeEventListener("pagehide", saveNow);
      hold(collect(), document.activeElement === textarea);
      if (timerRef.current) saveNow();
      mountedRef.current = false;
    };
  }, [collect, hold, restore, save, textareaRef]);

  // The page got its conversation while the learner was already typing on:
  // the text goes along with the box.
  useLayoutEffect(() => {
    const next = conversationId || null;
    if (conversationRef.current === next) return;
    const typed = collect();
    hold(NOTHING, false);
    void saveWorkspaceDraft(NOTHING, ...place()).catch(() => {});
    conversationRef.current = next;
    inBoxRef.current = false;
    readFailedRef.current = false;
    rereadRef.current = null;
    restore();
    if (!isEmptyDraft(typed)) draftChanged();
  }, [collect, conversationId, draftChanged, hold, place, restore]);

  return { draftChanged, draftSent };
}
