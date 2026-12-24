"""Stage public code and locked dependencies only; never stage private Host state."""
from pathlib import Path
import hashlib
import json
import shutil

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).resolve().parent
DESTINATION = ROOT / "runtime" / "harness"
DESTINATION.mkdir(parents=True, exist_ok=True)
for path in DESTINATION.rglob("*"):
    if "node_modules" not in path.relative_to(DESTINATION).parts and path.name in {"profile", "control-token", "runtime.json", "credentials.dpapi", ".credentials.yaml", "sessions"}:
        raise RuntimeError("Private state found in public Harness runtime")
RUNTIME_SOURCE_FILES = ("package.json", "package-lock.json", "sidecar.mjs", "host.mjs", "workspaces.mjs", "workspace_http.mjs", "workspace_management.mjs", "workspace_records.mjs", "execution_tasks.mjs", "execution_errors.mjs", "operation_receipts.mjs", "immutable_deliveries.mjs", "capabilities.mjs", "interaction_surfaces.mjs", "interaction_http.mjs", "public_web_fetch.mjs", "task_ledger.mjs", "documents.mjs", "credentials.mjs", "protocol.mjs", "credential_store.py", "surface_tools.mjs", "extensions.mjs", "repairs.mjs", "deployment_policy.mjs", "README.md", "pinned-source-build.json")
RUNTIME_SOURCE_FILES += ("configuration_transaction.mjs",)
RUNTIME_SOURCE_FILES += ("workspace_jobs.mjs", "background_windows.mjs")
# ADR-0017: the single owner of host approvals, imported by several modules.
RUNTIME_SOURCE_FILES += ("permission_policy.mjs",)
# Imported by host.mjs: provider step retries with Retry-After.
RUNTIME_SOURCE_FILES += ("step_retry.mjs", "compaction.mjs")
# ADR-0025: the single owner of the Host's JSON state files.
RUNTIME_SOURCE_FILES += ("state_files.mjs",)
# ADR-0088: arithmetic without a permission, imported by surface_tools.mjs.
RUNTIME_SOURCE_FILES += ("calculator.mjs",)
# ADR-0088: commands that only list files, imported by workspaces.mjs.
RUNTIME_SOURCE_FILES += ("listing_commands.mjs",)
# ADR-0108: stored conversations in the folders their headers name, imported by host.mjs.
RUNTIME_SOURCE_FILES += ("session_folders.mjs",)
# ADR-0093: the learner's question behind the Host's own context, imported by host.mjs.
RUNTIME_SOURCE_FILES += ("question_last.mjs",)
# ADR-0100: calls to model providers made by the Host, imported by sidecar.mjs.
RUNTIME_SOURCE_FILES += ("model_connections.mjs", "model_requests.mjs", "model_answers.mjs", "model_network.mjs")
RUNTIME_SOURCE_FILES += ("model_failures.mjs", "model_limits.mjs", "kept_thoughts.mjs")
# The Host reports each model call to the one usage record (ADR 0101).
RUNTIME_SOURCE_FILES += ("model_calls.mjs",)
# ADR-0036: limits that count only the time in which the computer was awake.
RUNTIME_SOURCE_FILES += ("awake.mjs",)
# ADR-0100: requests that the backend has built, on their way through the Host.
RUNTIME_SOURCE_FILES += ("model_relay.mjs", "model_seats.mjs")
# ADR-0104: the seats of every model connection (model_seats.mjs) and the one ledger for
# background work, which sidecar.mjs does not import yet.
RUNTIME_SOURCE_FILES += ("background_work.mjs", "background_seats.mjs", "background_runner.mjs", "background_work_http.mjs")
# ADR-0101: what a safety check declined stays out of later requests, imported by workspaces.mjs.
RUNTIME_SOURCE_FILES += ("declined_history.mjs", "earlier_answers.mjs")
# ADR-0110: what a later message has replaced is not sent again, imported by workspaces.mjs and compaction.mjs.
RUNTIME_SOURCE_FILES += ("superseded_context.mjs",)
# ADR-0036: what a model in Ollama holds, and the size of a request, imported by sidecar.mjs, the connections and compaction.mjs.
RUNTIME_SOURCE_FILES += ("ollama_window.mjs", "token_estimate.mjs")
# ADR-0036: the conversation that a new session starts from, imported by execution_tasks.mjs and compaction.mjs.
RUNTIME_SOURCE_FILES += ("conversation_seed.mjs",)
# ADR-0092: files keep the mark by which Excel knows UTF-8, imported by workspaces.mjs.
RUNTIME_SOURCE_FILES += ("marked_files.mjs",)
# ADR-0036: a tool that does not come back ends at its limit, imported by host.mjs.
RUNTIME_SOURCE_FILES += ("tool_time_limits.mjs",)
# ADR-0101: an answer that goes in circles ends, imported by host.mjs.
RUNTIME_SOURCE_FILES += ("repeated_steps.mjs",)
for name in RUNTIME_SOURCE_FILES:
    shutil.copy2(SOURCE / name, DESTINATION / name)
shutil.copytree(SOURCE / "node_modules", DESTINATION / "node_modules", dirs_exist_ok=True)
# These assets are required for real Windows managed-process and filesystem
# search execution. Refuse an incomplete public build rather than degrade at a
# teammate's first terminal call. The runner is rebuilt from pinned src/bin.ts.
native_assets = (
    "node_modules/@deepseek-ai/dsh-subprocess-local/lib/runner.js",
    "node_modules/@koromix/koffi-win32-x64/win32_x64/koffi.node",
    "node_modules/@vscode/ripgrep-win32-x64/bin/rg.exe",
    "node_modules/node-pty/prebuilds/win32-x64/conpty.node",
    "node_modules/node-pty/prebuilds/win32-x64/conpty_console_list.node",
    "node_modules/node-pty/prebuilds/win32-x64/conpty/conpty.dll",
    "node_modules/node-pty/prebuilds/win32-x64/conpty/OpenConsole.exe",
)
asset_receipts = []
for relative_path in native_assets:
    path = DESTINATION / relative_path
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"Required Windows Harness runtime asset missing: {relative_path}")
    asset_receipts.append({"path": relative_path, "bytes": path.stat().st_size,
                           "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
license_source = ROOT / "upstream" / "DeepSeekHarness" / "LICENSE"
for output in (SOURCE / "DEEPSEEK-HARNESS-LICENSE.txt", DESTINATION / "DEEPSEEK-HARNESS-LICENSE.txt", ROOT / "licenses" / "harness-MIT.txt"):
    shutil.copy2(license_source, output)
lock = json.loads((SOURCE / "package-lock.json").read_text(encoding="utf-8"))
manifest = {
    "source_repository": "https://github.com/deepseek-ai/deepseek-harness",
    "source_commit": "d743267388641bc76f17c45ce8b4c231aed1d32c",
    "official_package_version": "0.2.1-alpha.2",
    "artifact_origin": "公式 npm パッケージの依存関係を固定し、主なエントリーポイントと利用可能な実行用モジュールを指定のソースから esbuild 0.28.2 で再構築しました。src/bin.ts のサブプロセス実行部も含みます。使用しない Remote と Typert の生成メタデータは公式 npm 版を維持し、pinned-source-build.json に記録しています。",
    "entry": "runtime/harness/sidecar.mjs",
    "package_lock_sha256": hashlib.sha256((SOURCE / "package-lock.json").read_bytes()).hexdigest(),
    "windows_runtime_assets": asset_receipts,
    "packages": {name: {"version": value.get("version"), "integrity": value.get("integrity"), "resolved": value.get("resolved")} for name, value in lock["packages"].items() if name},
}
(DESTINATION / "dependency-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps({"ok": True, "destination": str(DESTINATION), "packages": len(manifest["packages"])}))
