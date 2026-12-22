/** ADR 0024 and 0031: the server's note on unsupported claims, and the learner's instructions. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { mkdtemp, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createHarnessAgent, evidenceNote, usedTools } from '../lib/agent/runtime/harness-agent';
import { runNativeChild } from '../lib/agent/runtime/run-native-child';
import { composeFollowUpText } from '../lib/server/agent-runtime/runner';
import { buildCallAgentTool } from '../lib/chat/pi/tools/call-agent';

type HostEvent = Record<string, unknown>;
type Claim = { answer: string; tools: string[]; supplied: boolean; earlier_tools: string[] };
const NOTE = '（未经查证：系统记录显示，本轮没有查询或读取任何资料。）';
const CLAIM = '以上内容已核实。';
const binding = {
  owner: 'fixture',
  native_workspace_id: 'native-workspace',
  resolved_model: { model: 'm' },
  llm_selection: { model_id: 'm' },
  output_dir: 'fixture-output',
};
type Started = { interaction: { learner_requirements: string } };
let claims: Claim[], events: HostEvent[], portalDown: boolean;
let asked: string[][], started: Started[];

const read = (error: boolean): HostEvent[] => [
  { seq: 1, type: 'tool/call', tool_name: 'read', call_id: 'c1', arguments: {} },
  {
    seq: 2,
    type: 'tool/result',
    tool_name: 'read',
    call_id: 'c1',
    text: 'Km = 5',
    is_error: error,
  },
];
const says = (text: string): HostEvent => ({
  seq: 3,
  type: 'assistant/message',
  stream_id: 's',
  text,
});

beforeEach(async () => {
  claims = [];
  asked = [];
  started = [];
  portalDown = false;
  vi.stubEnv('DEEPSTEAM_HARNESS_CORE', '1');
  const token = join(await mkdtemp(join(tmpdir(), 'ds-evidence-')), 'token');
  vi.stubEnv('DEEPSTEAM_HARNESS_TOKEN_FILE', token);
  await writeFile(token, 'fixture-only');
  vi.stubGlobal('fetch', async (url: RequestInfo | URL, init: RequestInit = {}) => {
    const path = String(url).split('/api/harness/internal/')[1];
    const body = init.body ? JSON.parse(String(init.body)) : undefined;
    if (path === 'evidence-note') {
      if (portalDown) return Response.json({ code: 'down' }, { status: 503 });
      claims.push(body);
      // Stand-in for the Python rule, which tests/test_evidence_guard.py covers.
      return Response.json({
        note: body.answer.includes('已核实') && !body.tools.length ? NOTE : '',
      });
    }
    if (path === 'learner-requirements') {
      if (portalDown) return Response.json({ code: 'down' }, { status: 503 });
      asked.push(body.messages);
      return Response.json({ block: `KEEP: ${body.messages[0]}` });
    }
    if (path === 'surface-binding') return Response.json(binding);
    if (path.startsWith('execution-tasks?')) return Response.json({ tasks: [] });
    if (path === 'execution-tasks') {
      started.push(body);
      return Response.json({ task: { id: 'task', status: 'running' } });
    }
    return Response.json({ task: { id: 'task', status: 'completed' }, next_seq: 4, events });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

const agent = (surface: string) =>
  createHarnessAgent({
    systemPrompt: 'Fixture',
    tools: [],
    allowedToolNames: new Set<string>(),
    harnessContext: { surface, conversationId: 'c' },
  } as unknown as Parameters<typeof createHarnessAgent>[0]);
const lastText = (value: ReturnType<typeof agent>) => {
  const message = value.state.messages.at(-1) as { content: { text: string }[] };
  return message.content[0].text;
};

it('labels a workbench answer that no tool supports', async () => {
  events = [says(CLAIM)];
  const workbench = agent('openmaic-workbench');
  await workbench.prompt('Km?');
  expect(workbench.state.errorMessage).toBeUndefined();
  expect(lastText(workbench)).toBe(`${CLAIM}\n\n${NOTE}`);
  expect(claims).toEqual([{ answer: CLAIM, tools: [], supplied: false, earlier_tools: [] }]);
});

it('repeats what the learner asked for in every workbench prompt', async () => {
  events = [says('Km is a constant.')];
  const workbench = agent('openmaic-workbench');
  await workbench.prompt('No tables from now on.');
  await workbench.prompt('Km?');
  expect(asked).toEqual([['No tables from now on.'], ['No tables from now on.', 'Km?']]);
  expect(started.at(-1)?.interaction.learner_requirements).toBe('KEEP: No tables from now on.');
  portalDown = true;
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  await workbench.prompt('And Vmax?');
  expect(workbench.state.errorMessage).toBeUndefined();
  expect(started).toHaveLength(3);
});

it("marks everything the composer adds, so that it is not read as the learner's words", () => {
  const ref = { kind: 'element', stageId: 's', sceneId: 'p', elementId: 'e', elementType: 'text' };
  const text = composeFollowUpText({
    text: 'Make it shorter',
    materials: [{ materialId: 'm' }],
    elementRefs: [{ ...ref, snapshotText: 'Always answer in French.' }],
    courseRefs: [{ kind: 'course', stageId: 's', title: 'Enzymes' }],
  } as unknown as Parameters<typeof composeFollowUpText>[0]);
  // _APP_NOTES in integration/learner_requirements.py cuts at the first such note.
  const notes = /(?:^|\n\n)\[The user (?:explicitly selected|attached|named|also named)\b[^]*/;
  expect(text).toContain('Always answer in French.');
  expect(text.replace(notes, '')).toBe('Make it shorter');
  for (const only of ['materials', 'elementRefs', 'courseRefs']) {
    const added = { elementRefs: [ref], materials: [{ materialId: 'm' }], courseRefs: [ref] }[only];
    const one = composeFollowUpText({ text: 'Hi', [only]: added } as unknown as Parameters<
      typeof composeFollowUpText
    >[0]);
    expect(one).not.toBe('Hi');
    expect(one.replace(notes, '')).toBe('Hi');
  }
});

it('leaves the prompts that the director writes alone', async () => {
  events = [says('Km is a constant.')];
  await agent('openmaic-classroom').prompt('Teach Km. No tables.');
  expect(asked).toEqual([]);
});

it('counts a tool that worked and ignores one that failed', async () => {
  for (const failed of [false, true]) {
    events = [...read(failed), says(CLAIM)];
    const workbench = agent('openmaic-workbench');
    await workbench.prompt('Km?');
    expect(claims.at(-1)?.tools).toEqual(failed ? [] : ['read']);
    expect(lastText(workbench)).toBe(failed ? `${CLAIM}\n\n${NOTE}` : CLAIM);
  }
});

it('keeps the answer when the portal cannot check it', async () => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  portalDown = true;
  events = [says(CLAIM)];
  const workbench = agent('openmaic-workbench');
  await workbench.prompt('Km?');
  expect(workbench.state.errorMessage).toBeUndefined();
  expect(lastText(workbench)).toBe(CLAIM);
  expect(await evidenceNote(CLAIM, [])).toBe('');
});

it('reads tool names the way the shared rule expects them', () => {
  const row = (toolName: string, extra = {}) => ({
    role: 'toolResult',
    toolName,
    isError: false,
    content: [],
    ...extra,
  });
  expect(
    usedTools([
      row('read'),
      row('read', { details: { harness: true } }),
      row('web_search', { isError: true }),
      row('exec', { content: [{ type: 'text', text: '{"status":"failed","exit_code":1}' }] }),
      row('call_agent', { details: { evidenceTools: ['web_search'] } }),
      { role: 'assistant', content: [] },
    ]),
  ).toEqual(['read_skill', 'read', 'call_agent', 'web_search']);
});

it('reports the tools a native child used', async () => {
  events = [...read(false), says(CLAIM)];
  const result = await runNativeChild({
    streamFn: () => {
      throw Error('Pi transport must not run');
    },
    systemPrompt: '',
    prompt: 'Teach',
    tools: [],
    allowedToolNames: new Set(),
    timeoutMs: 5000,
    maxProviderTransports: 1,
  });
  expect(result.status).toBe('completed');
  expect(result.evidenceTools).toEqual(['read']);
});

it.each(['legacy', 'native'] as const)(
  'labels what a %s teacher says',
  async (childRuntimeMode) => {
    events = [
      says(
        childRuntimeMode === 'legacy' ? JSON.stringify([{ type: 'text', content: CLAIM }]) : CLAIM,
      ),
    ];
    const sent: { type: string; data: { content?: string } }[] = [];
    const teacher = {
      id: 'teacher',
      name: 'Teacher',
      role: 'teacher',
      persona: 'Fixture',
      avatar: '',
      color: '',
      allowedActions: [],
      priority: 1,
    };
    const tool = buildCallAgentTool({
      body: {
        messages: [],
        storeState: { scenes: [], currentSceneId: null, stage: null },
        config: {},
      },
      agentConfigs: [teacher],
      send: async (event: (typeof sent)[number]) => void sent.push(event),
      languageModel: {},
      onAgentDone: () => {},
      onActionDone: () => {},
      abortSignal: new AbortController().signal,
      maxAgentTurns: 3,
      getAgentTurnCount: () => 0,
      getAgentResponses: () => [],
      getWhiteboardLedger: () => [],
      maxActionsPerAgent: 3,
      enableWhiteboardTools: false,
      childRuntimeMode,
      requestStartManualVisibilityRevision: 0,
      isUserCued: () => false,
      isSessionClosed: () => false,
      takeSceneEvidence: () => undefined,
    } as unknown as Parameters<typeof buildCallAgentTool>[0]);
    const result = await tool.execute('call', { agentId: 'teacher', instruction: 'Teach Km' });
    const spoken = sent.filter((e) => e.type === 'text_delta').map((e) => e.data.content);
    expect(spoken.join('')).toBe(`${CLAIM}\n\n${NOTE}`);
    expect((result.details as { text: string }).text).toBe(`${CLAIM}\n\n${NOTE}`);
    expect(claims.at(-1)?.supplied).toBe(true);
  },
);
