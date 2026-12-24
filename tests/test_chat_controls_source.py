"""The chat-control bundle patches now live in the web source.

1. Every behaviour scripts/patch_chat_controls.py and scripts/patch_chat_consent.py
   add to the r11.6 bundle has an anchor in upstream/DeepTutor/web, so a
   refactor cannot silently drop one (a clean build must contain them all).
2. The patchers still serve an old bundle: without a source marker they take
   their pinned-bundle path (and fail closed on anything unknown).
3. On a build from source they change nothing: the transforms are no-ops and
   both scripts exit 0 with "already included", in --check mode too.

Runs offline with any Python 3.10+: python -I -B tests/test_chat_controls_source.py
"""
from pathlib import Path
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "upstream" / "DeepTutor" / "web"
CONTROLS = runpy.run_path(str(ROOT / "scripts" / "patch_chat_controls.py"))
CONSENT = runpy.run_path(str(ROOT / "scripts" / "patch_chat_consent.py"))


def source(relative: str) -> str:
    return (WEB / relative).read_text(encoding="utf-8")


def function_body(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


# layer -> (file, anchors). Each anchor is the source form of one behaviour.
ANCHORS = {
    "v1 navigation ticket: a late read never takes focus": (
        "features/chat/ChatStateAdapter.tsx",
        ["const ticket = options?.revalidate ? null : ++navigationRef.current;",
         "if (ticket !== null && navigationRef.current !== ticket) return;",
         "navigationRef.current += 1;"]),
    "v1 a live stream is never replaced by an older snapshot": (
        "features/chat/ChatStateAdapter.tsx",
        ["if (ownsStream(key)) {", "messagesAtRead !== stateRef.current.sessions[key]?.messages"]),
    "v1 acknowledged, idempotent Stop and Stop before the turn id": (
        "features/chat/ChatStateAdapter.tsx",
        ["const requestStop = useCallback(", "record.cancelId ??= newCommandId();",
         "runner.cancelOnStart = true;", "requestStopRef.current?.(record, event.turn_id);"]),
    "v1 a retired connection cannot end or fill a later turn": (
        "features/chat/ChatStateAdapter.tsx",
        ["if (record.retiredTurns.has(event.turn_id)) return;",
         "if (record.turn && event.turn_id !== record.turn) return;",
         "const lateMeta = runnersRef.current.get(record.key) !== record;",
         "stateRef.current.sessions[effectiveKey]?.sessionTitle !== record.oldTitle"]),
    "v1 a protocol rejection retires the outbox; a lost start ends calmly": (
        "features/chat/ChatStateAdapter.tsx",
        ['if (event.source === "transport") {', "const startLost ="]),
    "v1 a hidden stream does not move the reader": (
        "features/chat/ChatStateAdapter.tsx",
        ["if (selectedKey === effectiveKey || selectedKey === record.initialKey) {"]),
    "v1 a listed turn is resumed; a parked question keeps waiting": (
        "features/chat/ChatStateAdapter.tsx",
        ["const listedStatus = listedTurnStatus({", 'listedStatus === "waiting_input"']),
    "v1 background refresh after DONE and model saves win over reads": (
        "features/chat/ChatStateAdapter.tsx",
        ["loadSessionRef.current?.(sessionId, { revalidate: true })",
         "modelSaveVersions.current.get(key) !== modelRevision"]),
    "v1 an edit only goes to the conversation still on screen": (
        "features/chat/ChatStateAdapter.tsx",
        ["if (generation !== runtimeGeneration.current || stateRef.current.selectedKey !== key) {"]),
    "v1 one reply delivery at a time, never racing a Stop": (
        "features/chat/ChatStateAdapter.tsx",
        ['if (existingRunner?.stopping || existingRunner?.cancelOnStart) return refuse("stopping");',
         "if (runner.replyCommand?.pending && runner.replyCommand.question === question) {"]),
    "v2 control actions mirrored; changed controls survive a read": (
        "features/chat/ChatStateAdapter.tsx",
        ["if (isMirroredControlAction(action.type)) {", "const merged = mergeChangedControls(",
         "stateRef.current = reducer(stateRef.current, merged);"]),
    "v3 confirmed tool selection, or a scope while unread": (
        "features/chat/ChatStateAdapter.tsx",
        ["options?.chatToolSelection ?? session.enabledTools",
         "tools: hasOptionalToolScope(finalTurnConfig) ? null : effectiveTools"]),
    "v4 branch-aware regeneration with language and model": (
        "features/chat/ChatStateAdapter.tsx",
        ["const target = regenerateTarget(", 'type: "DISPLACE_BRANCH_ANSWER"',
         "overrides.target_assistant_id = target.targetAssistantId;",
         "llm_selection: session.llmSelection ?? null", "replyParent: question,"]),
    "v5 single delivery with receipt discovery after reconnect": (
        "features/chat/ChatStateAdapter.tsx",
        ["const sendOnce = useCallback(", "if (needsSingleDelivery(command as { type?: string })) {",
         "if (!regenerateReceiptMatches(event, record.checkReceipt)) {",
         "const recoverInterrupted = useCallback("]),
    "v5 answers bound to the rendered question version": (
        "features/chat/ChatStateAdapter.tsx",
        ["const gate = gateUserReply({", "waiting_version = gate.waitingVersion;",
         "const rendered = ensureSelectedSession(renderedStateRef.current);"]),
    "v5 regenerated branch choice saved after DONE": (
        "features/chat/ChatStateAdapter.tsx",
        ["const replacedQuestion = displacedPlacementRef.current.get(effectiveKey)?.question;"]),
    "v6 regeneration request id": (
        "features/chat/ChatStateAdapter.tsx", ["regeneration_request_id: requestId"]),
    "v7..v9 per-turn, fail-closed, durable computer access": (
        "features/chat/ChatStateAdapter.tsx",
        ["const narrowStartAccess = useCallback(", "rememberSubmissionAccess(",
         "runner.client.rewritePending((queued) =>", "workspaceAccess,",
         "draftFailedSubmissions(", "draftFailedSubmissionKey(replaySnapshot.workspaceId)"]),
    "v9 typed text cannot settle a permission review": (
        "features/chat/model/chat-controls.ts",
        ['return { ok: false, reason: "permission_review" };']),
    "v7..v9 access registry shared with the desktop controls": (
        "lib/workspace-access-views.ts",
        ['const VIEWS = "__deepSteamAccessViews";', 'if (!registry?.size) return "workspace";']),
    "transport: non-durable send and pre-flush rewrite": (
        "features/chat/transport/UnifiedTurnClient.ts",
        ["onConnectionState(listener", "send(message: OutboundTurnCommand, options: { durable?: boolean } = {})"]),
    "transport: queued commands can be narrowed before a flush": (
        "features/chat/transport/TurnRuntimeClient.ts", ["rewritePending(rewrite"]),
    "start command carries workspace_access": (
        "features/chat/controllers/buildStartTurnInput.ts", ["workspace_access: input.workspaceAccess"]),
    "page: tool settings read twice, failure keeps the last choice": (
        "features/chat/components/ChatWorkspace.tsx",
        ["const list = await readToolSettings(", "const scope = toolScopeForSend(",
         "if (userEnabledTools !== null) {"]),
    "page: text meant for a question stays in the composer": (
        "features/chat/components/ChatWorkspace.tsx",
        ["const refusal = takeReplyRefusal();", "const kept = keptReplyNotice(refusal);", "prefillInputRef.current?.(content);"]),
    "reading and mastery composers keep text meant for a waiting question": (
        "components/reading/workspace/ReadingComposer.tsx",
        ["const refusal = takeReplyRefusal();", "const kept = keptReplyNotice(refusal);"]),
    "mastery composer keeps text meant for a waiting question": (
        "components/space/learning/MasteryComposer.tsx",
        ["const refusal = takeReplyRefusal();", "const kept = keptReplyNotice(refusal);"]),
    "message list: card bound to its waiting version": (
        "components/chat/home/AskUserOptions.tsx",
        ["...waitingReceipt(event)", "waiting_turn_id: waitingTurn"]),
    "consent card in ordinary chat": (
        "components/chat/home/AskUserOptions.tsx",
        ["const PermissionCard = memo(function PermissionCard(",
         "permission_options_valid: permissionOptionsValid(obj.questions, questions)",
         "data-deepsteam-consent={PERMISSION_CARD_SOURCE_MARKER}"]),
    "source markers reach the build": (
        "features/chat/ChatStateAdapter.tsx", ["__deepSteamChatControls =\n      CHAT_CONTROLS_SOURCE_MARKER"]),
    "page marker reaches the build": (
        "features/chat/components/ChatWorkspace.tsx", ["__deepSteamChatPage = CHAT_PAGE_SOURCE_MARKER"]),
}


class SourceAnchors(unittest.TestCase):
    def test_every_ported_behaviour_has_its_anchor(self):
        for layer, (relative, anchors) in ANCHORS.items():
            text = source(relative)
            for anchor in anchors:
                with self.subTest(layer=layer, anchor=anchor[:50]):
                    self.assertTrue(anchor in text, f"{relative} lost: {anchor}")

    def test_markers_match_the_patchers(self):
        self.assertIn(f'"{CONTROLS["SOURCE_MARKER"]}"', source("features/chat/model/chat-controls.ts"))
        self.assertIn(f'"{CONTROLS["PAGE_SOURCE_MARKER"]}"', source("lib/chat-tool-scope.ts"))
        self.assertIn(f'"{CONSENT["SOURCE_MARKER"]}"', source("components/chat/home/permission-card.ts"))
        self.assertEqual(CONTROLS["CONSENT_SOURCE_MARKER"], CONSENT["SOURCE_MARKER"])

    def test_v10_calm_failures_hold_in_source(self):
        # The release paths v10 silenced never toast in source either.
        adapter = source("features/chat/ChatStateAdapter.tsx")
        for start, end in (("const recoverInterrupted = useCallback(", "recoverInterruptedRef.current = recoverInterrupted;"),
                           ("const requestStop = useCallback(", "requestStopRef.current = requestStop;")):
            body = function_body(adapter, start, end)
            self.assertNotIn("notify(", body, start)
        self.assertIn("learner-failure", adapter)


class OldBundleStillPatched(unittest.TestCase):
    def test_unknown_bundle_without_marker_fails_closed(self):
        with self.assertRaises(ValueError):
            CONTROLS["transform"]("let C=(0,T.useCallback)(()=>(u.current+=1,")
        with self.assertRaises(ValueError):
            CONTROLS["transform_page"]("sendMessage:V,cancelStreamingTurn:X,submitUserReply:Y,")
        with self.assertRaises(ValueError):
            CONSENT["patch"]("function S(e,{allowNoQuestions:t=!1}={})$.displayName=\"InteractiveAskUserCard\";")

    def test_consent_overlay_round_trips_on_an_old_fragment(self):
        fragment = "head" + CONSENT["PARSER"] + "mid" + CONSENT["WRAPPER"] + "tail"
        patched = fragment
        for old, new in CONSENT["CHANGES"]:
            patched = CONSENT["replace"](patched, old, new)
        self.assertIn(CONSENT["MARKER"], patched)
        self.assertNotIn(CONSENT["SOURCE_MARKER"], patched)
        self.assertEqual(CONSENT["strip_patch"](patched), fragment)

    def test_controls_layers_apply_to_their_v1_fragment(self):
        original = "head" + CONTROLS["HELPERS"] + "tail"
        patched = original
        for old, new in CONTROLS["V10_CHANGES"]:
            patched = CONTROLS["replace_once"](patched, old, new)
        self.assertNotEqual(patched, original)
        self.assertNotIn(CONTROLS["SOURCE_MARKER"], patched)


class SourceBuildIsNoOp(unittest.TestCase):
    def snippet(self, marker: str) -> str:
        # Minified output of the ported source keeps the marker as a literal.
        return 'let a=1;globalThis.__x="' + marker + '";' + CONTROLS["HELPERS"][:40]

    def test_transforms_leave_a_source_build_untouched(self):
        for name, marker in (("transform", CONTROLS["SOURCE_MARKER"]),
                             ("transform_page", CONTROLS["PAGE_SOURCE_MARKER"]),
                             ("transform_messages", CONTROLS["CONSENT_SOURCE_MARKER"])):
            text = self.snippet(marker)
            with self.subTest(name=name):
                self.assertEqual(CONTROLS[name](text), text)
        text = self.snippet(CONSENT["SOURCE_MARKER"])
        self.assertEqual(CONSENT["patch"](text), text)
        self.assertEqual(CONSENT["strip_patch"](text), text)


class ScriptsOnABuild(unittest.TestCase):
    """Run both scripts against a throwaway install tree."""

    def build(self, chunks: dict[str, str]) -> Path:
        temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, temp, True)
        (temp / "scripts").mkdir()
        for name in ("patch_chat_controls.py", "patch_chat_consent.py"):
            shutil.copy(ROOT / "scripts" / name, temp / "scripts" / name)
        root = temp / "runtime" / "native-frontends" / "web"
        directory = root / ".next-contest" / "static" / "chunks"
        directory.mkdir(parents=True)
        for name, text in chunks.items():
            (directory / name).write_text(text, encoding="utf-8")
        (temp / "runtime" / "native-frontend.json").write_text(
            json.dumps({"root": "runtime/native-frontends/web"}), encoding="utf-8")
        return temp

    def run_script(self, tree: Path, name: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", "-B", str(tree / "scripts" / name), *args],
                              capture_output=True, text=True, timeout=60,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    def test_source_build_reports_already_included(self):
        tree = self.build({
            "app-1a2b.js": 'x="' + CONTROLS["SOURCE_MARKER"] + '"',
            "page-3c4d.js": 'y="' + CONTROLS["PAGE_SOURCE_MARKER"] + '"',
            "chat-5e6f.js": 'z="' + CONSENT["SOURCE_MARKER"] + '"',
        })
        for name in ("patch_chat_controls.py", "patch_chat_consent.py"):
            for args in ((), ("--check",)):
                with self.subTest(name=name, args=args):
                    result = self.run_script(tree, name, *args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("already included", result.stdout)

    def test_partial_source_build_is_refused(self):
        tree = self.build({"app.js": 'x="' + CONTROLS["SOURCE_MARKER"] + '"'})
        result = self.run_script(tree, "patch_chat_controls.py", "--check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("only part", result.stderr)

    def test_old_bundle_without_its_chunks_fails_closed(self):
        tree = self.build({"other.js": "let a=1;"})
        for name in ("patch_chat_controls.py", "patch_chat_consent.py"):
            with self.subTest(name=name):
                result = self.run_script(tree, name, "--check")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("already included", result.stdout)


if __name__ == "__main__":
    unittest.main()
