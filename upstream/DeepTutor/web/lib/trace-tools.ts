/**
 * Naming a tool call that came from an external provider.
 *
 * The pure half of the activity row's tool vocabulary — the part with actual
 * logic, kept out of the component so it can be tested directly. Icon and verb
 * assembly stays in `TracePanels`, which is where the glyphs live.
 *
 * The provider identity is *read* from trace metadata (`tool_source` /
 * `tool_provider`, stamped by the tool dispatcher from the tool object itself),
 * never recovered by parsing the tool name. `mcp_<server>_<tool>` has no
 * unambiguous split once a server's own name contains an underscore, and
 * guessing wrong renames the tool in front of the reader.
 */

/** Which external provider a tool belongs to. `source` is `"mcp"` or `"cli"`. */
export type ToolProvider = { source: string; id: string };

/**
 * The bare tool name inside an MCP server, e.g. `WolframAlpha`.
 *
 * Stripped with the server id rather than by splitting on underscores. Falls
 * back to the full name when the prefix does not match, so a renamed server or
 * an unexpected shape degrades to something true rather than something mangled.
 */
export function mcpToolLabel(toolName: string, serverId: string): string {
  if (!serverId) return toolName;
  const prefix = `mcp_${serverId}_`;
  return toolName.startsWith(prefix) ? toolName.slice(prefix.length) : toolName;
}

/**
 * A CLI app invocation's arguments, as one display line.
 *
 * They arrive as an array precisely because no shell parses them, so this joins
 * for reading only — nothing downstream splits it again. An argument containing
 * a space is therefore shown as-is: this is a label, not a command to copy.
 */
export function cliArgvLabel(args: unknown): string {
  if (Array.isArray(args)) return args.map((item) => String(item)).join(" ");
  return typeof args === "string" ? args.trim() : "";
}

/**
 * Clip *text* to *max* characters on a word boundary where one is close by.
 *
 * Progress lines and command lines both land in the row's trailing slot, which
 * is one line wide; a mid-word cut reads as corruption rather than truncation.
 */
export function clipLabel(text: string, max: number): string {
  const value = text.trim();
  if (value.length <= max) return value;
  const cut = value.slice(0, max);
  const lastSpace = cut.lastIndexOf(" ");
  return `${lastSpace > max * 0.6 ? cut.slice(0, lastSpace) : cut}…`;
}

/** A provider's own progress line, formatted for the row's trailing slot. */
export function formatProgressLabel(message: string, max = 64): string {
  return clipLabel(message, max);
}

/** Which glyph family a provider row uses. Resolved to a component by the view. */
export type ProviderGlyph = "link" | "command";

/** How one activity row reads: leading glyph, action verb, trailing detail. */
export type ProviderRow = {
  glyph: ProviderGlyph;
  /** Already translated. */
  verb: string;
  /** The trailing detail, or `null` for none. */
  chip: string | null;
  /** Render the chip in a mono face. */
  mono: boolean;
};

/**
 * How to label a tool call that came from an MCP server or a CLI app, or `null`
 * when it is neither.
 *
 * Returned as data — a glyph *name*, not a component — so the whole decision is
 * testable without rendering, while the hand-drawn marks stay in the view.
 *
 * Both cases put the thing the reader recognises in the verb (the service, the
 * app) and the specific action in the trailing detail. Without this the row
 * falls through to title-casing a generated name: `mcp_wolfram_WolframAlpha`
 * becomes "Mcp Wolfram Wolframalpha", which names neither.
 */
export function describeProviderTool(
  toolName: string,
  args: Record<string, unknown> | undefined,
  provider: ToolProvider | null | undefined,
  t: (key: string, opts?: Record<string, unknown>) => string,
): ProviderRow | null {
  if (!provider?.source) return null;
  if (provider.source === "mcp") {
    return {
      glyph: "link",
      verb: t("Using {{service}}", { service: provider.id || toolName }),
      chip: mcpToolLabel(toolName, provider.id) || null,
      mono: true,
    };
  }
  if (provider.source === "cli") {
    return {
      glyph: "command",
      verb: t("Running {{app}}", { app: provider.id || toolName }),
      // The arguments *are* the command. They arrive as an array precisely
      // because no shell parses them, so this is a label and nothing splits it
      // again.
      chip: clipLabel(cliArgvLabel(args?.args), 48) || null,
      mono: true,
    };
  }
  // A provider kind this build does not know about. Better an honest generic row
  // than a confident wrong one.
  return null;
}

/**
 * What each tool does, in the reader's words.
 *
 * Without an entry the row falls back to the title-cased tool name, and a
 * Chinese page shows "Mastery Quiz" or "Glob". `tests/trace-tools.test.ts`
 * therefore checks that every tool DeepTutor defines, and every tool the Host
 * offers, has one. Tools whose row also needs its own chip are described in
 * `TracePresentation`.
 */
export const TOOL_VERBS: Record<string, string> = {
  // One-to-one learning
  mastery_status: "Checking your progress",
  mastery_materials: "Going through all your materials",
  mastery_build: "Building the outline",
  mastery_revise: "Adjusting the outline",
  mastery_quiz: "Preparing a question",
  mastery_practice: "Preparing a practice question",
  mastery_grade: "Checking your answer",
  mastery_assess: "Assessing your explanation",
  mastery_explain: "Asking you to explain",
  mastery_reteach: "Explaining it again",
  mastery_micro_drill: "Preparing a micro-drill",
  mastery_micro_drill_result: "Checking your answer",
  mastery_repair_question: "Replacing the question",
  mastery_skip_question: "Skipping the question",
  mastery_defer_objective: "Setting this point aside",
  mastery_note_explained: "Noting what was explained",
  mastery_profile: "Saving your learning preferences",
  mastery_mode: "Changing how you learn",
  mastery_paths: "Looking up your topics",
  mastery_topics: "Looking up your topics",
  mastery_switch: "Switching topic",
  mastery_leave: "Leaving the topic",
  mastery_sessions: "Looking up study sessions",
  mastery_new_session: "Starting a study session",
  mastery_open_session: "Opening a study session",
  course_overview: "Looking over the course",
  course_material: "Reading course material",
  course_edit: "Updating the course",
  course_handoff: "Suggesting where to go next",
  reading_list_tabs: "Looking at the open reading tabs",
  reading_switch_tab: "Switching the reading tab",
  learning_status: "Checking your learning record",
  learning_records: "Checking your learning record",
  learning_update: "Updating your learning record",
  question_bank: "Checking the question bank",
  knowledge_frontier: "Finding what to learn next",
  // Reading
  material_outline: "Reading the table of contents",
  read_material: "Reading the material",
  search_material: "Searching the material",
  reader_goto: "Turning to a page",
  reader_annotate: "Adding an annotation",
  view_figure: "Looking at a figure",
  read_document: "Reading the document",
  read_document_image: "Looking at a page",
  read_image: "Looking at an image",
  prepare_documents: "Preparing documents",
  document_queue: "Checking document progress",
  document_engine_status: "Checking the document reader",
  workspace_document_read: "Reading the document",
  workspace_document_image: "Looking at a page",
  workspace_document_prepare: "Preparing documents",
  // Files and commands
  read: "Reading file",
  write: "Writing file",
  edit: "Editing file",
  glob: "Finding files",
  grep: "Searching files",
  pwsh: "Running command",
  calculate: "Calculating",
  present: "Handing over files",
  catalog_workspace: "Listing files",
  workspace_list: "Listing files",
  workspace_read: "Reading file",
  workspace_search: "Searching files",
  workspace_export: "Exporting files",
  workspace_present: "Handing over files",
  execute_workspace_task: "Working on the task",
  load_workspace_dependencies: "Loading tools",
  job_list: "Checking background jobs",
  job_output: "Checking background jobs",
  job_kill: "Stopping a background job",
  // Planning and progress
  todo_write: "Updating the task list",
  read_task_progress: "Checking task progress",
  save_task_progress: "Saving task progress",
  exit_plan_mode: "Presenting the plan",
  ask_user_question: "Asking you",
  solve_plan: "Planning the solution",
  solve_replan: "Revising the plan",
  solve_finish_step: "Finishing a step",
  cron: "Managing scheduled tasks",
  // The page the learner has open
  surface_tools: "Checking what this page can do",
  read_surface_context: "Reading this page",
  invoke_surface_tool: "Using this page's tools",
  // Notes, papers and pictures
  list_notebook: "Looking through the notebook",
  preprint: "Searching papers",
  research_lit: "Searching papers",
  research_audit: "Checking the research",
  submit_visualization: "Visualizing",
  imagegen: "Creating an image",
  videogen: "Creating a video",
  // Partners and assistants
  partner_read: "Recalling memory",
  partner_search: "Recalling memory",
  partner_memorize: "Saving memory",
  propose_partner: "Proposing a Partner",
  invoke_other: "Proposing a Partner follow-up",
  consult_subagent: "Consulting an assistant",
  // Setup
  load_harness_tools: "Loading tools",
  inspect_setup: "Checking the setup",
  apply_setting: "Changing a setting",
  request_credential: "Asking for a key",
  run_setup_job: "Running the setup",
  manage_extension: "Managing extensions",
  manage_repair: "Managing repairs",
  // The windows of the computer
  cua_driver_native__list_apps: "Looking for a window",
  cua_driver_native__list_windows: "Looking for a window",
  cua_driver_native__get_window_state: "Looking at a window",
  cua_driver_native__verify_state: "Looking at a window",
  cua_driver_native__zoom: "Looking at a window",
  cua_driver_native__get_desktop_state: "Looking at the screen",
  cua_driver_native__get_screen_size: "Looking at the screen",
  cua_driver_native__launch_app: "Opening a program",
  cua_driver_native__bring_to_front: "Arranging a window",
  cua_driver_native__set_window_frame: "Arranging a window",
  cua_driver_native__invoke_menu: "Choosing from a menu",
  cua_driver_native__click: "Clicking in a window",
  cua_driver_native__double_click: "Clicking in a window",
  cua_driver_native__right_click: "Clicking in a window",
  cua_driver_native__drag: "Dragging in a window",
  cua_driver_native__scroll: "Scrolling a window",
  cua_driver_native__type_text: "Typing into a window",
  cua_driver_native__set_value: "Typing into a window",
  cua_driver_native__press_key: "Pressing keys",
  cua_driver_native__hotkey: "Pressing keys",
  cua_driver_native__clipboard_read: "Reading the clipboard",
  cua_driver_native__clipboard_write: "Writing to the clipboard",
};

/** The browser that the agent opens for itself, not the learner's own. */
const OWN_BROWSER = "mcp__playwright-mcp__browser_";

/** What was done in a window, in the few words that fit the row. */
function windowDetail(args: Record<string, unknown> | undefined): string | null {
  const keys = args?.keys ?? args?.path;
  const value = Array.isArray(keys)
    ? keys.join(args?.keys ? "+" : " › ")
    : args?.text ?? args?.value ?? args?.key ?? args?.name;
  return typeof value === "string" && value.trim() ? clipLabel(value, 48) : null;
}

/** Note apps connected by the learner. Their tools all start with one prefix. */
const NOTE_APPS: Array<[prefix: string, name: string]> = [
  ["ima_", "IMA"],
  ["marginnote_", "MarginNote"],
  ["obsidian_", "Obsidian"],
  ["zotero_", "Zotero"],
];

/**
 * The row of a tool that needs no chip logic of its own, or null when nothing
 * is known about it.
 */
export function describeKnownTool(
  toolName: string,
  args: Record<string, unknown> | undefined,
  t: (key: string, opts?: Record<string, unknown>) => string,
): { verb: string; chip: string | null; mono: boolean } | null {
  if (toolName.startsWith(OWN_BROWSER)) {
    const url = typeof args?.url === "string" ? args.url.trim() : "";
    return { verb: t("Using the browser"), chip: clipLabel(url, 48) || null, mono: false };
  }
  const app = NOTE_APPS.find(([prefix]) => toolName.startsWith(prefix));
  const verb = app
    ? t("Using {{service}}", { service: app[1] })
    : Object.hasOwn(TOOL_VERBS, toolName)
      ? t(TOOL_VERBS[toolName])
      : null;
  if (!verb) return null;
  if (toolName.startsWith("cua_driver_native__")) return { verb, chip: windowDetail(args), mono: false };
  if (toolName === "calculate" && Array.isArray(args?.steps)) {
    // The last step is what the tutor wanted to know.
    return { verb, chip: clipLabel(String(args.steps.at(-1) ?? "").trim(), 48) || null, mono: true };
  }
  // A pattern says more than the folder it was searched in, so order matters.
  for (const key of ["pattern", "command", "query", "file_path", "path"]) {
    const value = args?.[key];
    if (typeof value !== "string" || !value.trim()) continue;
    const text = key.endsWith("path")
      ? (value.trim().replace(/[\\/]+$/, "").split(/[\\/]/).pop() ?? "")
      : value.trim();
    return { verb, chip: clipLabel(text, 48) || null, mono: key !== "query" };
  }
  return { verb, chip: null, mono: false };
}
