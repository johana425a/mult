"""Patchers for compiled bundles versus a frontend built from the web source.

scripts/patch_management_ui.py and scripts/patch_video_settings.py still patch
an older installed bundle, but a build from the current web source already
contains the same behaviour. For such a build both exit 0 without touching a
file, also with --check. No runtime or built frontend is needed: the old
bundles are represented by the exact anchors the patchers rewrite.
Run: python -I -B -m pytest tests/test_source_ported_patches.py
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "upstream" / "DeepTutor" / "web"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MANAGEMENT = load("patch_management_ui")
VIDEO = load("patch_video_settings")
SYNC = load("sync_desktop_controls")


class FakeInstall:
    """runtime/native-frontend.json pointing at a staged build with chosen chunks."""

    def __init__(self, dist: str, chunks: dict[str, str]):
        self.root = Path(tempfile.mkdtemp(prefix="ds-frontend-"))
        build = self.root / "runtime" / "native-frontends" / "fixture"
        self.chunks = build / dist / "static" / "chunks"
        for name, text in chunks.items():
            path = self.chunks / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        (self.root / "runtime" / "native-frontend.json").write_text(
            json.dumps({"root": "runtime/native-frontends/fixture"}), encoding="utf-8")

    def snapshot(self):
        return {path: path.read_bytes() for path in sorted(self.chunks.rglob("*")) if path.is_file()}

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)


def run_main(module, install: FakeInstall, *argv: str):
    previous = module.ROOT
    module.ROOT = install.root
    try:
        return module.main(list(argv))
    finally:
        module.ROOT = previous


def source_build_chunks(markers) -> dict[str, str]:
    # Markers land in different chunks of a real build; spread them out.
    return {f"{index}-{index:016x}.js": f'(self.webpackChunk_N_E||[]).push([[{index}],{{1:e=>{{e.exports="{marker}"}}}}]);'
            for index, marker in enumerate(markers)}


class SourceBuildsAreLeftAlone(unittest.TestCase):
    def check_noop(self, module, dist):
        install = FakeInstall(dist, source_build_chunks(module.SOURCE_MARKERS))
        self.addCleanup(install.close)
        before = install.snapshot()
        self.assertEqual(run_main(module, install), 0)
        self.assertEqual(run_main(module, install, "--check"), 0)
        self.assertEqual(install.snapshot(), before)

    def test_management_controls_already_included(self):
        for dist in (".next-contest-native", ".next-contest"):
            with self.subTest(dist=dist):
                self.check_noop(MANAGEMENT, dist)

    def test_video_and_settings_controls_already_included(self):
        for dist in (".next-contest-native", ".next-contest"):
            with self.subTest(dist=dist):
                self.check_noop(VIDEO, dist)

    def test_partial_marker_set_is_not_mistaken_for_a_source_build(self):
        for module in (MANAGEMENT, VIDEO):
            with self.subTest(module=module.__name__):
                install = FakeInstall(".next-contest-native", source_build_chunks(module.SOURCE_MARKERS[:-1]))
                self.addCleanup(install.close)
                self.assertFalse(module.source_build_includes(install.chunks))
                with self.assertRaises(SystemExit) as raised:
                    run_main(module, install, "--check")
                self.assertIn("Unexpected frontend build", str(raised.exception.code))

    def test_markers_are_emitted_by_the_source(self):
        controls = (WEB / "components/education/DesktopControls.tsx").read_text(encoding="utf-8")
        for marker in MANAGEMENT.SOURCE_MARKERS:
            self.assertIn(f"'{marker}'", controls)
        self.assertIn("data-deepsteam-source={DESKTOP_CONTROLS_SOURCE}",
                      (WEB / "components/education/AccessLevelControl.tsx").read_text(encoding="utf-8"))
        self.assertIn("data-deepsteam-source={WORKSPACE_AGENT_SOURCE}",
                      (WEB / "components/education/HarnessWorkspaceAgent.tsx").read_text(encoding="utf-8"))
        sources = {
            "deepsteam-reading-controls-v1": "components/reading/workspace/BilibiliSubtitleControls.tsx",
            "refreshSignal": "context/ReadingContext.tsx",
            "This check makes no inference request.": "components/settings/SubagentSettingsEditor.tsx",
            "Check the built-in Harness service and delegation settings.": "features/settings/navigation/settings-nav.ts",
        }
        self.assertEqual(set(sources), set(VIDEO.SOURCE_MARKERS))
        for marker, file in sources.items():
            self.assertIn(marker, (WEB / file).read_text(encoding="utf-8"), file)

    def test_patched_old_bundle_never_reads_as_a_source_build(self):
        # The injected integration code must not carry the source markers.
        for name in ("background_jobs.js", "management_controls.js", "workspace_interactions.js", "bilibili_controls.js"):
            text = (ROOT / "integration/frontend" / name).read_text(encoding="utf-8")
            for marker in MANAGEMENT.SOURCE_MARKERS + VIDEO.SOURCE_MARKERS[:1]:
                self.assertNotIn(marker, text, name)


class OldBundlesStillPatch(unittest.TestCase):
    def test_management_transform_installs_once_and_is_idempotent(self):
        for shared in (True, False):
            with self.subTest(shared=shared):
                changes = MANAGEMENT.plan(shared)
                bundle = ";\n".join(old for old, _ in changes.values())
                patched = MANAGEMENT.transform(bundle, shared)
                self.assertNotEqual(patched, bundle)
                self.assertEqual(MANAGEMENT.transform(patched, shared), patched)
                self.assertEqual(patched.count("/*dsManagement:"), len(changes))
                self.assertIn("createManagementControls", patched)
                if not shared:
                    self.assertIn("createWorkspaceInteractions", patched)
                    self.assertIn("answer_nonce", patched)
                    self.assertIn("host_permission", patched)
                self.assertFalse(any(marker in patched for marker in MANAGEMENT.SOURCE_MARKERS))

    def test_management_transform_refuses_an_unknown_bundle(self):
        with self.assertRaises(ValueError):
            MANAGEMENT.transform("function unrelated(){}", True)

    def video_bundle(self, name: str) -> str:
        if name.startswith("4389"):
            return ('const{annotations:$,saveMark:I,removeMark:F}=(0,N.c)();'
                    '(0,a.jsx)(H,{materialId:e.material_id});'
                    'function H({materialId:e}){return null}'
                    'var Y=r(70165);function O(){}')
        if name.startswith("6549"):
            fetches = "".join('async function ' + method + '(e){return s(await (0,a.nr)((0,a.y0)('
                              '`${l}/materials/${e}' + suffix + '`),{cache:"no-store"}))}'
                              for method, suffix in (("d", ""), ("E", "/annotations")))
            return (fetches + 'let w=(0,i.useCallback)(async e=>{let t=++p.current;});'
                    + ";".join(old for old, _ in VIDEO.READER_MUTATIONS))
        if name.startswith("6509"):
            return '"配置 DeepSeek Harness 的 Python SDK 或后台命令行。";"Python SDK or headless CLI settings for DeepSeek Harness.";'
        return ";".join([
            'deepseek_harness:{effort:!0', 'title:er,description:Z?', 'en:"Connection & sync"}),description:Z?',
            'title:Z?A({zh:"Gateway status"', 'description:M.available?M.version:M.detail||',
            'M.available?Z?A({zh:"Reachable"', 'title:A({zh:"Model list",en:"Model list"}),description:ee?',
            'title:A({zh:"Model",en:"Model"}),description:A(',
            '(0,n.jsx)(p.pM,{title:A({zh:"Model",en:"Model"}),control:',
        ])

    def test_video_patch_applies_to_each_pinned_chunk_and_is_idempotent(self):
        for name in VIDEO.FILES:
            with self.subTest(chunk=name):
                bundle = self.video_bundle(name)
                patched = VIDEO.patch(name, bundle)
                self.assertTrue(patched.startswith(VIDEO.MARKER))
                self.assertEqual(VIDEO.patch(name, patched), patched)
                self.assertNotIn("deepsteam-reading-controls-v1", patched)
        reader = VIDEO.patch("6549-af8b82254ba0c0b9.js", self.video_bundle("6549"))
        self.assertIn(VIDEO.READER_REFRESH, reader)
        player = VIDEO.patch("4389.7a182d92a1133388.js", self.video_bundle("4389"))
        self.assertIn("openMaterial:refreshVideo", player)
        self.assertIn("refreshSignal", player)

    def test_old_bundle_without_runtime_node_is_not_reported_as_included(self):
        install = FakeInstall(".next-contest", {"6509-816a6fa1ca79d4c4.js": "unrelated"})
        self.addCleanup(install.close)
        self.assertFalse(VIDEO.source_build_includes(install.chunks))


class SourceCopiesStayInSync(unittest.TestCase):
    def test_web_desktop_controls_match_integration(self):
        for name, (target, _) in SYNC.MODULES.items():
            with self.subTest(module=target):
                self.assertEqual((SYNC.TARGET / target).read_text(encoding="utf-8"), SYNC.render(name))

    def test_sync_check_command(self):
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/sync_desktop_controls.py"), "--check"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


# Each behaviour that used to be added by a text patch, and the source anchor
# that now carries it. (patch, file under web/, anchor)
PORTED = [
    ("patch_management_ui: jobs panel and access views", "components/education/AccessLevelControl.tsx",
     "createManagementControls(React, AccessLevelSelector, BackgroundJobs, standaloneCopy)"),
    ("patch_management_ui: access failure offers retry", "components/education/AccessLevelControl.tsx",
     "if (active) onChange?.(null)"),
    ("patch_management_ui: nothing shown before the saved level", "components/education/AccessLevelControl.tsx",
     "if (!available) return null\n  if (compact)"),
    ("patch_management_ui: keep-workspace button has focus", "components/education/AccessLevelControl.tsx",
     "<button data-autofocus type=\"button\" className={pageActionClass('secondary')}"),
    ("patch_management_ui: interaction cards", "components/education/HarnessWorkspaceAgent.tsx",
     "<WorkspaceInteractions key={session.id}"),
    ("patch_management_ui: per-session drafts", "components/education/HarnessWorkspaceAgent.tsx",
     "useTaskDrafts(workspaceId, session?.id)"),
    ("patch_management_ui: per-session drafts", "hooks/useTaskDrafts.ts",
     "workspaceDraftKey(workspaceId, sessionId)"),
    ("patch_management_ui: access re-check before sending", "components/education/HarnessWorkspaceAgent.tsx",
     "const current = (await api.access()).default_access"),
    ("patch_management_ui: run-scoped stop", "components/education/HarnessWorkspaceAgent.tsx",
     "await api.cancel(session.id, session.run_id)"),
    ("patch_management_ui: read-only moved workspaces", "components/education/HarnessWorkspaceAgent.tsx",
     "<ReadOnlyHistory workspace={selected}"),
    ("patch_management_ui: 24,000 character limit", "lib/workspace-agent-tasks.ts",
     "MAX_WORKSPACE_TASK_CHARS = 24000"),
    ("patch_management_ui: turn carries the access level", "lib/harness-workspace.ts",
     "access_level: accessLevel"),
    ("patch_management_ui: cancel carries the run", "lib/harness-workspace.ts", "{ run_id: runId }"),
    ("workspace_interactions: host permission nonce", "lib/desktop-controls/workspace-interactions.js",
     "nonce:record.answer_nonce"),
    ("workspace_interactions: host-issued cards only", "lib/desktop-controls/workspace-interactions.js",
     "record?.host_permission===true"),
    ("patch_video_settings: in-place subtitle refresh", "components/reading/workspace/BilibiliSubtitleControls.tsx",
     "refreshSignal: controller.signal, isCurrent: () => current(state)"),
    ("patch_video_settings: reader passes openMaterial", "components/reading/workspace/MediaReadingStage.tsx",
     "openMaterial={openMaterial}"),
    ("patch_video_settings: cancellable material read", "lib/reading-api.ts", "signal: options.signal"),
    ("patch_video_settings: background refresh", "context/ReadingContext.tsx",
     "return refreshMaterial(typeof candidate === \"string\" ? candidate : candidate.material_id, options);"),
    ("patch_video_settings: annotation writes tracked", "context/ReadingContext.tsx", "writes.pending--;"),
    ("patch_video_settings: harness effort hidden", "components/settings/SubagentSettingsEditor.tsx", "effort: false,"),
    ("patch_video_settings: harness model row hidden", "components/settings/SubagentSettingsEditor.tsx",
     "{!isHarness && <SettingRow"),
    ("patch_video_settings: settings blurb", "features/settings/navigation/settings-nav.ts",
     "检查内置 Harness 服务和委托设置。"),
    ("20261015-first-run-polish: calm no-model hint", "components/common/UnifiedModelControl.tsx",
     "No model is connected yet. Open Connect model, pick a provider and add its key to get started."),
    ("20261015-sidebar-workspace: add workspace", "components/sidebar/SidebarShell.tsx",
     "<SidebarAddWorkspace variant=\"rail\" />"),
    ("20261015-sidebar-workspace: Ctrl+O", "components/sidebar/SidebarAddWorkspace.tsx",
     "aria-keyshortcuts=\"Control+O\""),
    ("20261015-ui-refresh: theme", "app/deepsteam-theme.css", "--background:#fcf9f4"),
    ("20261015-ui-refresh: provider icons", "lib/provider-branding.ts",
     "vercel_ai_gateway: { file: \"vercel.svg\", mono: true },"),
    ("20261016-dialog-fix", "app/globals.css",
     "animation: ds-page-in var(--motion-slow) var(--motion-ease) backwards;"),
    ("20261016-experience: interface locale", "lib/datetime.ts", "export function interfaceLocale(): string {"),
    ("20261016-experience: desktop hides Invidious", "components/reading/library/AddMaterialsDialog.tsx",
     "{!isDeepSteamDesktopLocation() && <button"),
    ("20261016-experience: new collection from a library row", "components/reading/library/MaterialLibrary.tsx",
     "key: `library:${material.material_id}`,"),
]

# Patches that changed files outside the web tree; now in their source files.
ELSEWHERE = [
    ("20261015-providers", "upstream/DeepTutor/deeptutor/services/provider_registry.py", "DeepSteam 2026-10-15 providers"),
    ("20261015-providers: first-run language", "scripts/initialize_deepsteam.py", "def system_languages()"),
    ("20261016-harness-stop", "integration/harness/workspaces.mjs", "DeepSteam 2026-10-16 stop-then-send"),
    ("20261016-walkthrough: transcript", "integration/harness/workspaces.mjs", "DeepSteam 2026-10-16 transcript"),
    ("20261016-walkthrough: demo reuse", "portal/app.py", "DeepSteam 2026-10-16 demo reuse"),
    ("20261016-responsiveness", "upstream/DeepTutor/deeptutor/services/workspace/catalog.py",
     "DeepSteam 2026-10-15 responsiveness"),
    ("20261016-responsiveness: workspaces", "integration/workspace_management.py", "DeepSteam 2026-10-16 workspaces"),
    ("20261016-transition", "desktop/main.cjs", "function playStartupExit()"),
    ("20261016-installer-mark", "installer/DeepSteamSetup.cs", "class SetupHero : Control"),
]


class PortedBehaviourAnchors(unittest.TestCase):
    def test_web_source_anchors(self):
        for label, file, anchor in PORTED:
            with self.subTest(label):
                self.assertIn(anchor, (WEB / file).read_text(encoding="utf-8"))

    def test_other_source_anchors(self):
        for label, file, anchor in ELSEWHERE:
            with self.subTest(label):
                self.assertIn(anchor, (ROOT / file).read_text(encoding="utf-8"))

    def test_provider_icons_are_shipped_and_recorded(self):
        sources = json.loads((WEB / "public/provider-icons/sources.json").read_text(encoding="utf-8"))["assets"]
        for icon in sorted((ROOT / "patches/20261015-ui-refresh/icons").glob("*.svg")):
            with self.subTest(icon=icon.name):
                shipped = WEB / "public/provider-icons" / icon.name
                self.assertEqual(shipped.read_bytes(), icon.read_bytes())
                self.assertIn(icon.name, sources)

    def test_no_feature_page_animation_keeps_filling_a_transform(self):
        css = (WEB / "app/globals.css").read_text(encoding="utf-8")
        for rule in ("ds-page-in var(--motion-slow) var(--motion-ease) both",
                     "ds-rise var(--motion-slow) var(--motion-ease) both"):
            self.assertNotIn(rule, css)

    def test_no_hard_coded_en_us_dates_outside_chat(self):
        import re
        pattern = re.compile(r"(Intl\.(?:RelativeTimeFormat|DateTimeFormat)\(|\.toLocale(?:Date|Time)?String\()['\"]en-US['\"]")
        offenders = []
        for folder in ("app", "components", "context", "hooks", "lib", "shared", "features"):
            for path in (WEB / folder).rglob("*.ts*"):
                rel = path.relative_to(WEB).as_posix()
                if rel.startswith("features/chat/"):
                    continue  # owned by the chat port; see patches/README.md
                if pattern.search(path.read_text(encoding="utf-8")):
                    offenders.append(rel)
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
