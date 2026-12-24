import { callLLM } from '@/lib/ai/llm';
import { focusedNarrationCall } from '@/lib/server/classroom-narration-focus.cjs';
import { baseOutline, baseTitle, compactAdjacentSlides, continuedTitle, numberContinuedPages } from '@/lib/server/classroom-compact-scenes.cjs';
import { resolveQuizSourceImages } from '@/lib/server/classroom-quiz-images.cjs';
import { bindSourceImages } from '@/lib/server/classroom-source-references.cjs';
import { ONE_PAGE_GUIDANCE, PAGE_COUNT_GUIDANCE, SLIDE_LAYOUT_GUIDANCE, SIMPLE_SLIDE_GUIDANCE, findOrnamentOnlyPages, partOfTopicGuidance, tooFullGuidance } from '@/lib/server/classroom-page-quality.cjs';
import { classroomPrefetchWindow, orderedPrefetch, createClassroomTimings } from '@/lib/server/classroom-performance';
import {
  applyOutlineFallbacks,
  buildCompleteScene,
  buildVisionUserContent,
  changeOutlineType,
  generateSceneOutlinesFromRequirements,
  generateSceneActions,
  generateSceneContent,
  expandGeneratedSlidePages,
  layoutGeneratedSlidePages,
  isAbortError,
  LESSON_WAITS,
  PBLGenerationError,
  plotElement,
  plotOf,
  withGenerationRetry,
  type AICallFn,
  type AgentInfo,
  type GeneratedSceneContent,
  type GeneratedSlideContent,
  type GenerationRetryEvent,
  type PlottedImage,
  type SceneOutline,
} from '@openmaic/generation';
import type { PPTElement } from '@openmaic/dsl';
import { buildClassroomSourceImages, picturesForPages } from '@/lib/server/classroom-image-sources';
import { readLesson, reviewLesson, REVIEW_ROUNDS } from '@/lib/server/lesson-review';
import { withClassroomWrite } from '@/lib/server/classroom-lifecycle';
import type { KeptReplies, ModelReply } from '@/lib/server/kept-replies';
import { ensureLessonCheck } from '@/lib/deepsteam/lesson-check';
import { nanoid } from 'nanoid';
import { generatePBLV2Project } from '@/lib/pbl/v2/agents/planner';
import { getDefaultAgents } from '@/lib/orchestration/registry/store';
import { createLogger } from '@/lib/logger';
import type { ContestProviderOptions } from '@/lib/server/contest-provider';
import { isProviderKeyRequired } from '@/lib/ai/providers';
import { resolveClassroomWebSearchConfig } from '@/lib/server/web-search-config';
import { resolveModel } from '@/lib/server/resolve-model';
import { getStageModel, type LlmStage } from '@/lib/server/model-routes';
import type { LanguageModel } from 'ai';
import path from 'node:path';
import type { ThinkingConfig } from '@/lib/types/provider';
import { resolveVocationalActive } from '@/lib/config/feature-flags';
import { buildSearchQuery } from '@/lib/server/search-query-builder';
import { formatSearchResultsAsContext, searchWeb } from '@/lib/web-search';
import type { BaiduSubSources, WebSearchProviderId } from '@/lib/web-search/types';
import {
  ClassroomAlreadyExistsError,
  CLASSROOM_ID_MAX_ATTEMPTS,
  generateClassroomId,
  persistClassroom,
  releaseClassroomReservation,
  reserveClassroom,
  CLASSROOMS_DIR,
  writeJsonFileAtomic,
} from '@/lib/server/classroom-storage';
import {
  classroomTtsSummary,
  countNarratableSpeechActions,
  generateMediaForClassroom,
  replaceMediaPlaceholders,
  generateTTSForClassroom,
  type ClassroomTtsCoverage,
} from '@/lib/server/classroom-media-generation';
import { buildVideoManifestFromOutlines } from '@/lib/media/video-manifest';
import type { UserRequirements } from '@/lib/types/generation';
import type { Scene, Stage } from '@/lib/types/stage';
import { AGENT_COLOR_PALETTE, AGENT_DEFAULT_AVATARS } from '@/lib/constants/agent-defaults';
import { createSourceMaterial } from '@/lib/source-material';
import { createSourceContract, materialFirst, wrapGroundedAiCall } from '@/lib/server/source-grounding';

const log = createLogger('Classroom');

export class SceneContentGenerationError extends Error {
  readonly isRetryable = false;
  constructor(readonly code: 'OUTPUT_LIMIT' | 'SCENE_CONTENT_INVALID', detail: string) {
    super(`${code}: ${detail}`);
    this.name = 'SceneContentGenerationError';
  }
}

export interface GenerateClassroomInput {
  requirement: string;
  pdfContent?: import('@/lib/types/generation').ClassroomDocumentContent;
  enableWebSearch?: boolean;
  webSearchProviderId?: WebSearchProviderId;
  webSearchApiKey?: string;
  webSearchModelId?: string;
  baiduSubSources?: BaiduSubSources;
  enableImageGeneration?: boolean;
  enableVideoGeneration?: boolean;
  enableTTS?: boolean;
  agentMode?: 'default' | 'generate';
}

export type ClassroomGenerationStep =
  | 'initializing'
  | 'researching'
  | 'generating_outlines'
  | 'generating_scenes'
  | 'generating_media'
  | 'generating_tts'
  | 'persisting'
  | 'completed';

export interface ClassroomGenerationProgress {
  step: ClassroomGenerationStep;
  progress: number;
  message: string;
  scenesGenerated: number;
  totalScenes?: number;
}

export interface GenerateClassroomResult {
  resolvedModel?: Awaited<ReturnType<typeof resolveModel>>['resolvedModel'];
  modelSnapshot?: Awaited<ReturnType<typeof resolveModel>>['modelSnapshot'];
  stageModels?: Record<string, Awaited<ReturnType<typeof resolveModel>>['resolvedModel']>;
  id: string;
  url: string;
  stage: Stage;
  scenes: Scene[];
  scenesCount: number;
  createdAt: string;
  /**
   * Present when TTS was requested. Omitted when TTS is disabled.
   * `written` is 0 when synthesis saved no clips.
   */
  ttsCoverage?: ClassroomTtsCoverage;
  /**
   * Set when requested narration is incomplete (`written` < `total`) or the TTS phase failed.
   * A requested run with no narratable speech (`total` 0) has coverage and no warning.
   */
  warning?: string;
}

function stripCodeFences(text: string): string {
  let cleaned = text.trim();
  if (cleaned.startsWith('```')) {
    cleaned = cleaned.replace(/^```(?:json)?\s*\n?/, '').replace(/\n?```\s*$/, '');
  }
  return cleaned.trim();
}

async function generateAgentProfiles(
  requirement: string,
  languageDirective: string,
  aiCall: AICallFn,
): Promise<AgentInfo[]> {
  const systemPrompt =
    'You are an expert instructional designer. Generate agent profiles for a multi-agent classroom simulation. Return ONLY valid JSON, no markdown or explanation.';

  const userPrompt = `Generate agent profiles for a course with this requirement:
${requirement}

Requirements:
- Decide the appropriate number of agents based on the course content (typically 3-5)
- Exactly 1 agent must have role "teacher", the rest can be "assistant" or "student"
- Each agent needs: name, role, persona (2-3 sentences describing personality and teaching/learning style)
- Language directive for this course: ${languageDirective}
  Agent names and personas must follow this language directive.

Return a JSON object with this exact structure:
{
  "agents": [
    {
      "name": "string",
      "role": "teacher" | "assistant" | "student",
      "persona": "string (2-3 sentences)"
    }
  ]
}`;

  const response = await aiCall(systemPrompt, userPrompt);
  const rawText = stripCodeFences(response);
  const parsed = JSON.parse(rawText) as {
    agents: Array<{ name: string; role: string; persona: string }>;
  };

  if (!parsed.agents || !Array.isArray(parsed.agents) || parsed.agents.length < 2) {
    throw new Error(`Expected at least 2 agents, got ${parsed.agents?.length ?? 0}`);
  }

  const teacherCount = parsed.agents.filter((a) => a.role === 'teacher').length;
  if (teacherCount !== 1) {
    throw new Error(`Expected exactly 1 teacher, got ${teacherCount}`);
  }

  return parsed.agents.map((a, i) => ({
    id: `gen-server-${i}`,
    name: a.name,
    role: a.role,
    persona: a.persona,
  }));
}

/**
 * Reserve the classroom id before generating any media or TTS.
 *
 * Media and TTS write into `<CLASSROOMS_DIR>/<id>/{media,audio}`, so the id must
 * be claimed first: if the collision were only detected at persist time, the
 * retry would already have written the new classroom's media into an existing
 * classroom's directory and the retried document's media URLs would still point
 * at that other id. The reservation is an exclusive create of the classroom file
 * with a placeholder document (`reserved: true`, empty scenes) — the only token
 * that atomically covers the whole collision namespace, because a classroom
 * created through `POST /api/classroom` has a JSON file but no directory.
 * `readClassroom` hides reserved documents, so an in-flight (or crashed)
 * reservation is never served as an empty classroom. On `EEXIST` a fresh id is
 * generated and retried, bounded exactly like the create route. The process now
 * owns the id, so the final persist is an ordinary overwrite of that same file.
 */
async function reserveGeneratedClassroom(
  buildStage: (id: string) => Stage,
): Promise<{ id: string; stage: Stage }> {
  for (let attempt = 0; ; attempt += 1) {
    const id = generateClassroomId();
    const stage = buildStage(id);
    try {
      await reserveClassroom(id, stage);
      return { id, stage };
    } catch (error) {
      if (
        !(error instanceof ClassroomAlreadyExistsError) ||
        attempt >= CLASSROOM_ID_MAX_ATTEMPTS - 1
      ) {
        throw error;
      }
      log.warn(`Classroom id "${id}" already exists; reserving a fresh id`);
    }
  }
}

const TTS_PHASE_FAILED_WARNING = 'TTS generation phase failed';

function classroomTtsHeartbeatProgress(written: number, total: number): number {
  if (total <= 0) return 94;
  const ratio = Math.min(1, Math.max(0, written / total));
  return 94 + Math.floor(ratio * 3);
}

function ttsResultWarning(
  coverage: ClassroomTtsCoverage | undefined,
  fallback?: string,
): string | undefined {
  if (coverage && coverage.written < coverage.total) {
    return classroomTtsSummary(coverage.written, coverage.total);
  }
  return fallback;
}

/** The last resort for a page that the model could not lay out: its points as plain text. */
function plainSlide(outline: SceneOutline): GeneratedSlideContent {
  const box = (top: number, size: number, text: string) => ({ id: `text_${nanoid(8)}`, type: 'text' as const, left: 50, top, width: 900, height: 80,
    rotate: 0, defaultFontName: '', defaultColor: '#333333',
    content: `<p style="font-size:${size}px">${text.replace(/&/g, '&amp;').replace(/</g, '&lt;')}</p>` });
  const points = outline.keyPoints?.length ? outline.keyPoints : [outline.description];
  const [first, ...rest] = layoutGeneratedSlidePages({ elements: [box(50, 32, outline.title),
    ...points.map((point, index) => box(150 + index * 90, 24, point.replace(/^\[[^\]]*\]\s*/, '')))] });
  return { ...first, ...(rest.length ? { continuationSlides: rest } : {}) };
}

export async function generateClassroom(
  input: GenerateClassroomInput,
  options: {
    baseUrl: string;
    signal?: AbortSignal;
    onProgress?: (progress: ClassroomGenerationProgress) => Promise<void> | void;
    /** What the model wrote for this lesson before it stopped. */
    replies?: KeptReplies;
    modelConfig?: ContestProviderOptions['modelConfig'];
    ttsConfig?: ContestProviderOptions['ttsConfig'];
  },
): Promise<GenerateClassroomResult> {
  const { requirement, pdfContent } = input;

  await options.onProgress?.({
    step: 'initializing',
    progress: 5,
    message: 'Initializing classroom generation',
    scenesGenerated: 0,
  });

  const timings = createClassroomTimings();
  const resolvedConfiguration = await resolveModel({ ...options.modelConfig, stage: 'generate-classroom' });
  const {
    model: languageModel,
    modelInfo,
    modelString,
    baseUrl: modelBaseUrl,
    providerId,
    apiKey,
    thinkingConfig: classroomThinking,
  } = resolvedConfiguration;
  log.info(`Using server-configured model: ${modelString}`);

  // Fail fast if the resolved provider has no API key configured
  if (isProviderKeyRequired(providerId) && !apiKey) {
    throw new Error(
      `No API key configured for provider "${providerId}". ` +
        `Set the appropriate key in .env.local or server-providers.yml (e.g. ${providerId.toUpperCase()}_API_KEY).`,
    );
  }

  // The web-search query rewrite is a light, separable stage operators may route
  // to a cheaper model. It defaults to the classroom model and is only
  // re-resolved lazily (inside the web-search branch, and only when a route is
  // configured). This keeps a misconfigured optional route from aborting all
  // classroom generation, and skips the extra resolution when web search is off.
  let searchQueryModel = languageModel;
  let searchQueryThinking = classroomThinking;

  const hasVision = modelInfo?.capabilities?.vision ?? Boolean(options.modelConfig);
  const sourceImages = buildClassroomSourceImages(pdfContent);
  const everyImage = Object.fromEntries(sourceImages.map((image) => [image.id, image.src]));
  // The model reads every page; a slide shows figures, and a whole page only when nothing was cut out of it.
  const placeableImages = picturesForPages(sourceImages);
  const imageMapping = Object.fromEntries(placeableImages.map((image) => [image.id, image.src]));
  const sourceContract = createSourceContract(pdfContent?.text, sourceImages, modelInfo?.contextWindow ?? 16384, input.requirement);
  const userContent = (prompt: string, images?: Parameters<AICallFn>[2]) =>
    hasVision && images?.length ? materialFirst(prompt, images) : prompt;
  interface StageCall { model: LanguageModel; outputWindow?: number; thinking: ThinkingConfig | undefined }
  // DeepSteam reaches a model by the name of one execution, which is new in each attempt.
  const classroomModel = JSON.stringify(resolvedConfiguration.resolvedModel ?? modelString);
  /** One question to a model. Repeating it is the business of the caller, who knows what it is for. */
  const ask = (source: string, call: StageCall, system: string, content: ReturnType<typeof userContent>,
    signal = options.signal): Promise<ModelReply> => {
    const send = async (): Promise<ModelReply> => {
      const result = await callLLM(
        {
          model: call.model,
          messages: [
            { role: 'system', content: system },
            { role: 'user', content },
          ],
          maxOutputTokens: call.outputWindow,
          abortSignal: signal,
          maxRetries: 0,
        },
        source,
        undefined,
        call.thinking,
      );
      return { text: result.text, finishReason: result.finishReason,
        outputTokens: result.totalUsage?.outputTokens ?? result.usage?.outputTokens };
    };
    const model = call.model === languageModel ? classroomModel : typeof call.model === 'string' ? call.model : `${call.model.provider}:${call.model.modelId}`;
    return options.replies ? options.replies.reply([source, model, system, content], send) : send();
  };
  /** The outline and the reading of the finished lesson. Half of either reads like a whole one, so it is not used. */
  const aiCall: AICallFn = async (systemPrompt, userPrompt, images) => {
    const reply = await ask('generate-classroom', { model: languageModel, outputWindow: modelInfo?.outputWindow, thinking: classroomThinking },
      systemPrompt, userContent(userPrompt, images));
    if (reply.finishReason === 'length') {
      throw new SceneContentGenerationError('OUTPUT_LIMIT', `The answer was cut off at the model's output limit of ${modelInfo?.outputWindow ?? 'unknown'} tokens.`);
    }
    return reply.text;
  };

  // Per-stage model resolution for the scene pipeline. The classroom used to
  // bind a single `languageModel` (from the `generate-classroom` stage) into one
  // `sceneAiCall` closure shared by scene-content and scene-actions. That made
  // every `MODEL_ROUTES` entry for `scene-content` / `scene-content:<type>` /
  // `scene-actions` a no-op on this path — the browser UI already routes each
  // stage independently via /api/generate/*, but the one-shot skill API did not.
  //
  // Each stage is resolved lazily and only when a route is actually configured
  // (getStageModel returns undefined), so unrouted deployments pay zero extra
  // cost and reuse the classroom model. Resolution failure (e.g. an unknown
  // provider in the route) degrades to the classroom model with a warn, mirroring
  // the existing web-search-query-rewrite handling below — a misconfigured
  // optional route never aborts classroom generation.
  const stageModelCache = new Map<
    LlmStage,
    {
      model: LanguageModel;
      outputWindow?: number;
      thinking: ThinkingConfig | undefined;
    }
  >();

  const resolveStageModel = async (
    stage: LlmStage,
  ): Promise<{
    model: LanguageModel;
    outputWindow?: number;
    thinking: ThinkingConfig | undefined;
  }> => {
    const cached = stageModelCache.get(stage);
    if (cached) return cached;

    // No route configured → reuse the classroom model, no extra resolution.
    if (!getStageModel(stage)) {
      const fallback = {
        model: languageModel,
        outputWindow: modelInfo?.outputWindow,
        thinking: classroomThinking,
      };
      stageModelCache.set(stage, fallback);
      return fallback;
    }

    try {
      const resolved = await resolveModel({ ...options.modelConfig, stage });
      const entry = {
        model: resolved.model,
        outputWindow: resolved.modelInfo?.outputWindow,
        thinking: resolved.thinkingConfig,
      };
      log.info(`Stage "${stage}" routed to model: ${resolved.modelString}`);
      stageModelCache.set(stage, entry);
      return entry;
    } catch (err) {
      log.warn(
        `Stage "${stage}" route "${getStageModel(stage)}" could not be resolved; ` +
          `falling back to the generate-classroom model.`,
        err,
      );
      const fallback = {
        model: languageModel,
        outputWindow: modelInfo?.outputWindow,
        thinking: classroomThinking,
      };
      stageModelCache.set(stage, fallback);
      return fallback;
    }
  };

  // scene-content routes per outline type via the composite key
  // `scene-content:<type>` (slide/quiz/interactive/pbl), falling back to the
  // base `scene-content` route — same resolution the browser UI uses at
  // /api/generate/scene-content. Returns the aiCall plus the resolved model
  // and thinking config, because PBL scene generation drives its own LLM
  // calls through the model object (generatePBLSceneContent) rather than the
  // aiCall closure, and consumes the route's thinking config separately.
  const resolveSceneContentCall = async (outlineType?: string, onOutput?: (output: ModelReply) => Promise<void>, contentSignal?: AbortSignal) => {
    const stage = (outlineType ? `scene-content:${outlineType}` : 'scene-content') as LlmStage;
    const { model, outputWindow, thinking } = await resolveStageModel(stage);
    const aiCall: AICallFn = async (systemPrompt, userPrompt, images) => {
      const output = await ask('generate-classroom-scene', { model, outputWindow, thinking }, systemPrompt, userContent(userPrompt, images), contentSignal);
      await onOutput?.(output);
      if (output.finishReason === 'length') {
        throw new SceneContentGenerationError('OUTPUT_LIMIT', `The page was cut off at the model's output limit of ${outputWindow ?? 'unknown'} tokens. Make it shorter.`);
      }
      return output.text;
    };
    return { aiCall, model, thinking };
  };

  // agent-profiles routes via the `agent-profiles` stage (matches the browser
  // UI's /api/generate/agent-profiles). Lazy + cached like the scene stages.
  let agentProfilesAiCall: AICallFn | undefined;
  const getAgentProfilesAiCall = async (): Promise<AICallFn> => {
    if (agentProfilesAiCall) return agentProfilesAiCall;
    const { model, outputWindow, thinking } = await resolveStageModel('agent-profiles');
    agentProfilesAiCall = async (systemPrompt, userPrompt, _images) => {
      const result = await callLLM(
        {
          model,
          messages: [
            { role: 'system', content: systemPrompt },
            { role: 'user', content: userPrompt },
          ],
          maxOutputTokens: outputWindow,
        },
        'generate-classroom',
        undefined,
        thinking,
      );
      return result.text;
    };
    return agentProfilesAiCall;
  };

  // scene-actions routes via the `scene-actions` stage.
  let sceneActionsAiCall: AICallFn | undefined;
  const getSceneActionsAiCall = async (): Promise<AICallFn> => {
    if (sceneActionsAiCall) return sceneActionsAiCall;
    const { model, outputWindow, thinking } = await resolveStageModel('scene-actions');
    sceneActionsAiCall = async (systemPrompt, userPrompt, images) => {
      // What was said on earlier pages follows the material and only grows,
      // so the pictures of this one page come last.
      const narrate = (prompt: string) => ask('generate-classroom-scene', { model, outputWindow, thinking }, systemPrompt,
        hasVision && images?.length ? buildVisionUserContent(prompt, images) : prompt);
      let reply = await narrate(userPrompt);
      // Half a narration stops in the middle of the page. If the shorter one is cut too, its whole parts are used.
      if (reply.finishReason === 'length') {
        reply = await narrate(`${userPrompt}\n\nYour last answer was cut off at the output limit. Write the complete narration of this page again, much shorter.`);
      }
      return reply.text;
    };
    return sceneActionsAiCall;
  };

  const searchQueryAiCall: AICallFn = async (systemPrompt, userPrompt, _images) => {
    const result = await callLLM(
      {
        model: searchQueryModel,
        messages: [
          { role: 'system', content: systemPrompt },
          { role: 'user', content: userPrompt },
        ],
        maxOutputTokens: 256,
      },
      'web-search-query-rewrite',
      undefined,
      searchQueryThinking,
    );
    return result.text;
  };

  const requirements: UserRequirements = {
    requirement,
  };
  const vocationalActive = resolveVocationalActive(requirements);
  const pdfText = pdfContent?.text || undefined;

  await options.onProgress?.({
    step: 'researching',
    progress: 10,
    message: 'Researching topic',
    scenesGenerated: 0,
  });

  // Web search (optional, graceful degradation)
  let researchContext: string | undefined;
  if (input.enableWebSearch) {
    const webSearchConfig = resolveClassroomWebSearchConfig(input);
    if (webSearchConfig) {
      // Re-resolve the query-rewrite model only when explicitly routed. If
      // resolution itself fails (e.g. unknown provider in the route), fall back
      // to the classroom model here; a route with a missing key resolves fine
      // and surfaces only later in callLLM, which the outer try/catch below
      // degrades gracefully — either way the pipeline still works.
      const rewriteRoute = getStageModel('web-search-query-rewrite');
      if (rewriteRoute) {
        try {
          const rewriteResolved = await resolveModel({ ...options.modelConfig, stage: 'web-search-query-rewrite' });
          searchQueryModel = rewriteResolved.model;
          searchQueryThinking = rewriteResolved.thinkingConfig;
        } catch (err) {
          log.warn(
            `web-search-query-rewrite route "${rewriteRoute}" unavailable; using classroom model for query rewrite`,
            err,
          );
        }
      }
      try {
        const searchQuery = await buildSearchQuery(requirement, pdfText, searchQueryAiCall);

        log.info('Running web search for classroom generation', {
          hasPdfContext: searchQuery.hasPdfContext,
          rawRequirementLength: searchQuery.rawRequirementLength,
          rewriteAttempted: searchQuery.rewriteAttempted,
          finalQueryLength: searchQuery.finalQueryLength,
        });

        const searchResult = await searchWeb({
          providerId: webSearchConfig.providerId,
          query: searchQuery.query,
          apiKey: webSearchConfig.apiKey,
          baseUrl: webSearchConfig.baseUrl,
          baiduSubSources: webSearchConfig.baiduSubSources,
          claudeModelId: webSearchConfig.claudeModelId,
        });
        researchContext = formatSearchResultsAsContext(searchResult);
        if (researchContext) {
          log.info(`Web search returned ${searchResult.sources.length} sources`);
        }
      } catch (e) {
        log.warn('Web search failed, continuing without search context:', e);
      }
    } else {
      log.warn('enableWebSearch is true but no web search API key configured, skipping web search');
    }
  }

  await options.onProgress?.({
    step: 'generating_outlines',
    progress: 15,
    message: 'Generating scene outlines',
    scenesGenerated: 0,
  });

  /** The learner reads why nothing moves; a short pause is over before anyone looks. */
  const waitMessage = ({ limited, nextDelayMs }: GenerationRetryEvent): string | undefined => nextDelayMs < 5000 ? undefined
    : `${limited ? 'The model service takes no more questions for the moment.' : 'The model service does not answer.'} The lesson goes on in about ${Math.round(nextDelayMs / 1000)} seconds.`;
  /** Every page follows from the outline, so an answer that is none, or only a part of one, is asked for again. */
  const writeOutline = async () => {
    let feedback = '';
    for (let attempt = 1; ; attempt++) {
      let cutOff = false;
      try {
        const written = await withGenerationRetry(async () => {
          const result = await generateSceneOutlinesFromRequirements(
            requirements,
            pdfText,
            placeableImages,
            wrapGroundedAiCall((system, user, images) => aiCall(system, `${user}${PAGE_COUNT_GUIDANCE}${feedback}`, images), sourceContract, 'outline'),
            {
              imageGenerationEnabled: input.enableImageGeneration,
              videoGenerationEnabled: input.enableVideoGeneration,
              researchContext,
              imageMapping,
              visionEnabled: hasVision,
              // NO teacherContext — agents haven't been generated yet
            },
          );
          if (result.cause) throw result.cause;
          return result;
        }, { label: 'outline', signal: options.signal, waits: LESSON_WAITS, onRetry: async (event) => {
          log.warn(`Asking for the outline again (${event.attempt + 1}/${event.maxAttempts}) — ${event.reason}`);
          const message = waitMessage(event);
          if (message) await options.onProgress?.({ step: 'generating_outlines', progress: 15, message, scenesGenerated: 0 });
        } });
        if (written.success && written.data) return written.data;
        log.warn('The model wrote no usable outline:', written.error);
        if (attempt === 3) throw new Error(written.error || 'Failed to parse scene outlines response');
      } catch (error) {
        if (!(error instanceof SceneContentGenerationError)) throw error;
        log.warn(error.message);
        cutOff = true;
        if (attempt === 3) throw new Error('The plan of this lesson is longer than the selected model can write. Ask for fewer pages, choose a smaller part of the material, or choose another model.');
      }
      feedback = cutOff
        ? '\n\nYour last outline was cut off at the output limit. Write it again to its end: the same pages, with short descriptions and short key points.'
        : '\n\nYour last answer was not a usable outline. Return only the JSON object that is asked for, with a title for every page.';
    }
  };
  const { outlines: plannedOutlines, languageDirective, courseTitle, closingQuiz } = await writeOutline();
  // DeepSteam (ADR 0021): a classroom closes with a quiz, unless the learner wants none.
  const outlines = ensureLessonCheck(plannedOutlines, languageDirective, nanoid, closingQuiz);
  log.info(
    `Generated ${outlines.length} scene outlines (languageDirective: ${languageDirective}, courseTitle: ${courseTitle ?? 'n/a'})`,
  );

  await options.onProgress?.({
    step: 'generating_outlines',
    progress: 30,
    message: `Generated ${outlines.length} scene outlines`,
    scenesGenerated: 0,
    totalScenes: outlines.length,
  });

  // Resolve agents based on agentMode — now AFTER outlines so we can use languageDirective
  let agents: AgentInfo[];
  const agentMode = input.agentMode || 'default';
  if (agentMode === 'generate') {
    log.info('Generating custom agent profiles via LLM...');
    try {
      const agentProfilesCall = await getAgentProfilesAiCall();
      agents = await generateAgentProfiles(requirement, languageDirective, agentProfilesCall);
      log.info(`Generated ${agents.length} agent profiles`);
    } catch (e) {
      log.warn('Agent profile generation failed, falling back to defaults:', e);
      agents = getDefaultAgents();
    }
  } else {
    agents = getDefaultAgents();
  }

  const { id: stageId, stage } = await reserveGeneratedClassroom((id) => ({
    id,
    name: courseTitle || outlines[0]?.title || requirement.slice(0, 50),
    description: undefined,
    languageDirective,
    sourceMaterial: pdfContent?.text?.trim()
      ? { ...createSourceMaterial(pdfContent.text)!, images: sourceImages, requestContext: input.requirement }
      : undefined,
    videoManifest: buildVideoManifestFromOutlines(outlines),
    style: 'interactive',
    createdAt: Date.now(),
    updatedAt: Date.now(),
    // For LLM-generated agents, embed full configs so the client can
    // hydrate the agent registry without prior IndexedDB data.
    // For default agents, just record IDs — the client already has them.
    ...(agentMode === 'generate'
      ? {
          generatedAgentConfigs: agents.map((a, i) => ({
            id: a.id,
            name: a.name,
            role: a.role,
            persona: a.persona || '',
            avatar: AGENT_DEFAULT_AVATARS[i % AGENT_DEFAULT_AVATARS.length],
            color: AGENT_COLOR_PALETTE[i % AGENT_COLOR_PALETTE.length],
            priority: a.role === 'teacher' ? 10 : a.role === 'assistant' ? 7 : 5,
          })),
        }
      : {
          agentIds: agents.map((a) => a.id),
        }),
  }));

  // The reservation above claims the id; everything below owns it. If
  // generation throws before `persistClassroom` succeeds, release the
  // placeholder so a failed run does not burn the id or leave an unreadable
  // file behind. `persisted` is the completion marker.
  let persisted: Awaited<ReturnType<typeof persistClassroom>> | undefined;
  try {
    log.info('Stage 2: Generating scene content and actions...');
    type Report = (phase: 'content' | 'actions', event: Pick<GenerationRetryEvent, 'attempt' | 'maxAttempts' | 'reason'> & Partial<GenerationRetryEvent>) => Promise<void>;
    let scenes: Scene[] = [];
    /** Pages that show only their points, and whether a quiz was left out. The learner is told. */
    const bare = new Set<string>();
    let withoutQuiz = false;
    /** What each finished page was meant to teach, for making it again. */
    const plans = new Map<string, SceneOutline>();

    // Outside the publicly served classroom/media namespace: raw model output never reaches the learner.
    const retainFailedOutput = (label: string, reasons: string[], output?: ModelReply) =>
      withClassroomWrite(stageId, () => writeJsonFileAtomic(path.join(path.dirname(CLASSROOMS_DIR), 'generation-failures', stageId, `${label}.json`),
        { version: 1, reasons, output, sourceSha256: sourceContract?.sha256, private: true })).catch(error => log.warn('Could not retain a failed page', error));

    /** The content of one outline. A page that the model does not get right is made simpler, never left out. */
    const writeContent = async (planned: SceneOutline, page: { label: string; feedback?: string; baseline?: GeneratedSlideContent;
      signal?: AbortSignal; report?: Report }): Promise<{ outline: SceneOutline; content: GeneratedSceneContent }> => {
      let outline = applyOutlineFallbacks(planned, true, { allowProceduralSkill: vocationalActive });
      // With a page to correct, the generator puts the instruction beside that page itself.
      const asked = page.baseline ? '' : page.feedback ?? '';
      let feedback = asked;
      const wanted = outline.suggestedImageIds?.length
        ? placeableImages.filter((image) => outline.suggestedImageIds!.includes(image.id)) : placeableImages;
      // The shortest version so far that can be used but takes more than one page, and how often that happened.
      let spread: GeneratedSceneContent | undefined, tooFull = 0;
      const pagesOf = (content: GeneratedSceneContent) => expandGeneratedSlidePages(content).length;
      for (let attempt = 1, tries = 1; ; attempt++, tries++) {
        const { type } = outline;
        const reasons: string[] = [];
        let lastOutput: ModelReply | undefined, failureCode: string | undefined;
        const call = await resolveSceneContentCall(type, async output => { lastOutput = output; }, page.signal);
        const grounded = wrapGroundedAiCall(call.aiCall, sourceContract, 'content');
        const guidance = type !== 'slide' ? '' : attempt >= 3 && !spread ? SLIDE_LAYOUT_GUIDANCE + SIMPLE_SLIDE_GUIDANCE : SLIDE_LAYOUT_GUIDANCE;
        let content: GeneratedSceneContent | null = null;
        try {
          content = await withGenerationRetry(
            () => generateSceneContent(outline, (system, user, images) => grounded(system, `${user}${guidance}${feedback}`, images), {
              assignedImages: wanted,
              imageMapping,
              visionEnabled: hasVision,
              agents,
              languageDirective,
              paginateSlides: true,
              allowProceduralSkill: vocationalActive,
              ...(type === 'slide' && page.baseline ? { baselineContent: page.baseline, editDirective: page.feedback } : {}),
              logger: { debug: log.debug, info: log.info, warn: log.warn,
                error: (message: string, ...meta: unknown[]) => {
                  // Generator response previews are raw material: they stay in the private file.
                  if (message.startsWith('Response preview:')) return;
                  const detail = [message, ...meta.filter(value => typeof value === 'string')].join(' ').slice(0, 500);
                  reasons.push(detail); log.error(detail);
                } },
              onFailure: failure => { failureCode = failure.code; },
              ...(type === 'pbl'
                ? { pblLoopFallback: (input) => generatePBLV2Project(input, call.model, callLLM, { logger: log }, call.thinking) }
                : {}),
            }),
            { label: `${page.label} content`, signal: page.signal, waits: LESSON_WAITS, onRetry: (event) => page.report?.('content', event) },
          );
          if (content && type === 'quiz') content = await resolveQuizSourceImages(content, everyImage, stageId, CLASSROOMS_DIR);
          if (content && 'questions' in content && !content.questions.length) {
            reasons.push('The quiz holds no question.');
            content = null;
          }
          const empty = content && type === 'slide' ? findOrnamentOnlyPages(content) : [];
          if (empty.length) {
            reasons.push(`Page ${empty.join(', ')} holds only a title and decoration. Put the teaching content on every page.`);
            content = null;
          }
        } catch (error) {
          // A page that cannot be used is written again; a service that failed ends the lesson.
          const code = (error as { code?: string })?.code ?? '';
          if (!(error instanceof PBLGenerationError) && !['OUTPUT_LIMIT', 'SLIDE_LAYOUT_OVERFLOW', 'SLIDE_LAYOUT_UNSUPPORTED'].includes(code)
            && !/^Quiz |^Invalid quiz|^Unresolved quiz/.test((error as Error)?.message ?? '')) throw error;
          reasons.push((error as Error).message);
        }
        if (content && (type !== 'slide' || pagesOf(content) === 1)) return { outline, content };
        if (content || spread) {
          spread = content && (!spread || pagesOf(content) < pagesOf(spread)) ? content : spread!;
          if (++tooFull === (planned.onePage === true ? 3 : 2)) return { outline, content: spread };
          feedback = `${asked}${tooFullGuidance(pagesOf(spread))}${tooFull > 1 ? ONE_PAGE_GUIDANCE : ''}`;
          continue;
        }
        const detail = reasons.join(' | ') || failureCode || 'The answer held no usable page.';
        await retainFailedOutput(`${page.label.replace(/[^\w-]+/g, '-')}-${tries}`, reasons.length ? reasons : [detail], lastOutput);
        if (failureCode === 'prompt-unavailable') throw new SceneContentGenerationError('SCENE_CONTENT_INVALID', detail);
        await page.report?.('content', { attempt: Math.min(attempt, 2), maxAttempts: 3, reason: detail });
        if (attempt < (type === 'slide' || type === 'quiz' ? 3 : type === 'interactive' ? 2 : 1)) {
          feedback = `${asked}\n\nYour last version of this page could not be used: ${detail}\nWrite the complete page again without this fault. Keep all of its teaching content.`;
          continue;
        }
        if (page.baseline || type === 'quiz') throw new SceneContentGenerationError('SCENE_CONTENT_INVALID', `"${outline.title}": ${detail}`);
        if (type === 'slide') {
          bare.add(outline.id);
          return { outline, content: plainSlide(outline) };
        }
        // What could not be built as a program or project is taught on a slide.
        outline = changeOutlineType(outline, 'slide');
        feedback = '';
        attempt = 0;
      }
    };

    /** Narrate the pages of one outline, knowing what was said before them, and put them together. */
    const finishPages = async (outline: SceneOutline, content: GeneratedSceneContent, before: Scene[], after: string[],
      label: string, report?: Report, onPage?: (page: number, count: number) => Promise<void>): Promise<Scene[]> => {
      const contents = expandGeneratedSlidePages(content);
      const titles = contents.map((_, index) => continuedTitle(outline.title, index + 1));
      const made: Scene[] = [];
      const actionsAiCall = wrapGroundedAiCall(await getSceneActionsAiCall(), sourceContract, 'actions');
      for (const [index, page] of contents.entries()) {
        await onPage?.(index, contents.length);
        const told = [...before, ...made];
        const pageOutline = { ...outline, id: index ? `${outline.id}_page_${index + 1}` : outline.id, title: titles[index], order: told.length + 1 };
        const shown = 'elements' in page ? sourceImages.filter(image => page.elements.some(element => element.type === 'image' && element.src === image.src))
          .map(({ id, src, width, height }) => ({ id, src, width, height })) : [];
        const narrate = focusedNarrationCall(actionsAiCall, told, index, contents);
        const actions = await timings.measure('actions', { scene: told.length + 1, page: index + 1 }, () => withGenerationRetry(
          () => generateSceneActions(pageOutline, page, (system, user) => narrate(system, user, shown), {
            agents,
            languageDirective,
            ctx: { pageIndex: told.length + 1, totalPages: told.length + contents.length - index + after.length,
              allTitles: [...told.map(item => item.title), ...titles.slice(index), ...after],
              previousSpeeches: told.flatMap(scene => (scene.actions ?? []).filter(action => action.type === 'speech').map(action => action.text)) },
          }),
          { label: `${label} actions`, signal: options.signal, waits: LESSON_WAITS, onRetry: (event) => report?.('actions', event) },
        ));
        const scene = buildCompleteScene(pageOutline, page, actions, stageId) as Scene | null;
        if (!scene) throw new SceneContentGenerationError('SCENE_CONTENT_INVALID', `Page "${pageOutline.title}" could not be put together.`);
        plans.set(scene.id, pageOutline);
        made.push(scene);
      }
      return made;
    };

    const contentWindow = classroomPrefetchWindow({ service: resolvedConfiguration.resolvedModel?.provider, baseUrl: modelBaseUrl }, outlines,
      ['scene-content', 'scene-content:slide', 'scene-content:quiz', 'scene-content:interactive', 'scene-actions'].some(stage => Boolean(getStageModel(stage as LlmStage))));
    timings.setContentWindow(contentWindow);
    await options.onProgress?.({ step: 'generating_scenes', progress: 31,
      message: contentWindow === 2 ? 'Generating scene content (up to 2 pages in parallel)' : 'Generating scene content',
      scenesGenerated: 0, totalScenes: outlines.length });
    const progressAt = (done: number) => Math.min(90, Math.max(31, 30 + Math.floor((done / Math.max(outlines.length, 1)) * 60)));
    const reportFor = (index: number): Report => async (phase, event) => {
      const message = `Retrying scene ${index + 1}/${outlines.length} ${phase} (${Math.min(event.attempt + 1, event.maxAttempts)}/${event.maxAttempts}): ${outlines[index].title}`;
      log.warn(`${message} — ${event.reason}`);
      await options.onProgress?.({
        step: 'generating_scenes',
        progress: progressAt(index),
        message: (event.nextDelayMs && waitMessage(event as GenerationRetryEvent)) || message,
        scenesGenerated: scenes.length,
        totalScenes: scenes.length + outlines.length - index,
      });
    };
    /** The other pages are worth keeping: a lesson does without a quiz that could not be written. */
    const orWithoutQuiz = (outline: SceneOutline) => (error: unknown) => {
      if (outline.type !== 'quiz' || !(error instanceof SceneContentGenerationError)) throw error;
      log.warn(`The lesson goes on without a quiz: ${error.message}`);
      withoutQuiz = true;
      return { outline, content: null };
    };
    for await (const { index, value } of orderedPrefetch(outlines, (outline, index, signal) =>
      timings.measure('content', { scene: index + 1 }, () => writeContent(outline, { label: `scene ${index + 1}`, signal, report: reportFor(index) })
        .catch(orWithoutQuiz(outline))),
    { windowSize: contentWindow, signal: options.signal })) {
      const { outline, content } = value;
      if (!content) continue;
      const following = outlines.slice(index + 1).map(item => item.title);
      const made = await finishPages(outline, content, scenes, following, `scene ${index + 1}`, reportFor(index), async (page, count) => {
        // The outline count is not a final page count: readable layout may split it.
        await options.onProgress?.({
          step: 'generating_scenes',
          progress: progressAt(index),
          message: `Generating outline ${index + 1}/${outlines.length}, page ${page + 1}/${count}: ${outline.title}`,
          scenesGenerated: scenes.length + page,
          totalScenes: scenes.length + count + following.length,
        });
      });
      scenes = [...scenes, ...made];
      await options.onProgress?.({
        step: 'generating_scenes',
        progress: progressAt(index + 1),
        message: `Completed ${index + 1}/${outlines.length} outlines; ${scenes.length} pages generated`,
        scenesGenerated: scenes.length,
        totalScenes: scenes.length + following.length,
      });
    }

    scenes = bindSourceImages(compactAdjacentSlides(scenes, layoutGeneratedSlidePages), sourceImages);
    if (scenes.length === 0) throw new Error('No scenes were generated');
    // Generated pictures must exist before the lesson is read again; narration audio follows the reading.
    if (input.enableImageGeneration || input.enableVideoGeneration) {
      await options.onProgress?.({ step: 'generating_media', progress: 90,
        message: 'Generating media files', scenesGenerated: scenes.length, totalScenes: scenes.length });
      const mediaMap = await generateMediaForClassroom(outlines, stageId, options.baseUrl, options.signal);
      replaceMediaPlaceholders(scenes, mediaMap);
    }

    if (sourceContract) {
      /** The page as the model wrote it: pictures by their ids, formulas without their rendering. */
      const baselineOf = (scene: Scene): GeneratedSlideContent | undefined => scene.content.type !== 'slide' ? undefined : {
        background: scene.content.canvas.background,
        elements: scene.content.canvas.elements.map(element => element.type === 'latex' ? { ...element, html: undefined }
          : plotOf(element) ? plotElement(element as PlottedImage) as unknown as PPTElement
          : element.type === 'image' ? { ...element, src: placeableImages.find(image => image.src === element.src)?.id ?? element.src } : element),
      };
      /** A page that cannot be made better stays as it is; the next reading names what is still wrong with it. */
      const pageOrNothing = async (label: string, make: () => Promise<Scene[]>): Promise<Scene[]> => {
        try { return await make(); }
        catch (error) {
          if (!(error instanceof SceneContentGenerationError)) throw error;
          log.warn(`${label} was not usable: ${error.message}`);
          return [];
        }
      };
      const reviewed = await timings.measure('review', {}, () => reviewLesson({
        contract: sourceContract,
        scenes,
        ask: aiCall,
        fixedPages: outlines.some(outline => outline.onePage === true),
        signal: options.signal,
        onRound: (round, current) => options.onProgress?.({ step: 'generating_scenes', progress: 90 + round,
          message: `Checking the lesson against your material and goal (${round}/${REVIEW_ROUNDS})`,
          scenesGenerated: current.length, totalScenes: current.length }),
        keep: (round, current, findings) => withClassroomWrite(stageId, () => writeJsonFileAtomic(path.join(CLASSROOMS_DIR, stageId, `lesson-review-${round}.json`),
          { version: 2, sourceSha256: sourceContract.sha256, round, findings, scenes: current })),
        remake: (scene, faults, current) => pageOrNothing(`page ${scene.order} again`, async () => {
          const planned = plans.get(scene.id) ?? { id: scene.outlineId ?? scene.id, type: scene.type, title: scene.title, description: '', keyPoints: [], order: scene.order };
          const plan = { ...planned, title: baseTitle(planned.title) };
          const at = current.findIndex(item => item.id === scene.id);
          // The plan holds the points of the whole topic. What its other pages show must not be written once more.
          const topic = current.filter(item => item.type === 'slide' && item.outlineId && baseOutline(item.outlineId) === baseOutline(plan.id));
          const others = readLesson(topic, sourceContract.images).filter(page => page.scene.id !== scene.id)
            .map(({ page, lines }) => ({ number: page, text: lines.filter(line => !['spoken', 'discussion'].includes(line.label)).map(line => line.text).join('\n') }));
          const part = scene.type === 'slide' && others.length ? partOfTopicGuidance(topic.findIndex(item => item.id === scene.id) + 1, others) : '';
          const old = scene.content.type === 'interactive' ? scene.content.html : scene.content.type === 'quiz' ? JSON.stringify(scene.content.questions) : '';
          const { outline, content } = await writeContent(plan as SceneOutline, { label: `page ${at + 1} again`, signal: options.signal,
            baseline: baselineOf(scene), feedback: `${old ? `\n\nTHE PAGE AS IT IS NOW\n${old}\n` : ''}\nCorrect these faults of the page and keep everything else as it is:\n${faults.map(fault => `- ${fault}`).join('\n')}${part}` });
          return bindSourceImages(await finishPages(outline, content, current.slice(0, at), current.slice(at + 1).map(item => item.title), `page ${at + 1} again`), sourceImages);
        }),
        addPage: (gap, before, after) => pageOrNothing(`added page ${before.length + 1}`, async () => {
          const { outline, content } = await writeContent({ id: `added_${nanoid(6)}`, type: 'slide', title: gap.title, description: gap.teach,
            keyPoints: [gap.teach], order: before.length + 1 }, { label: `added page ${before.length + 1}`, signal: options.signal });
          return finishPages(outline, content, before, after.map(item => item.title), `added page ${before.length + 1}`);
        }),
      }));
      scenes = numberContinuedPages(reviewed.scenes);
      const { rounds, openPoints, unchecked } = reviewed.review;
      if (unchecked) log.warn(`The finished lesson could not be read to its end: ${unchecked}`);
      stage.sourceFidelity = { version: 2, status: unchecked ? 'unchecked' : openPoints.length ? 'open_points' : 'verified',
        sourceSha256: sourceContract.sha256, guarantee: false, rounds, openPoints };
    }
    log.info(`Pipeline complete: ${scenes.length} scenes generated`);

    // Phase: TTS generation
    let ttsCoverage: ClassroomTtsCoverage | undefined;
    let ttsFailureWarning: string | undefined;
    if (input.enableTTS) {
      await options.onProgress?.({
        step: 'generating_tts',
        progress: 94,
        message: 'Generating TTS audio',
        scenesGenerated: scenes.length,
        totalScenes: scenes.length,
      });

      try {
        ttsCoverage = await timings.measure('tts', {}, () => generateTTSForClassroom(
          scenes,
          stageId,
          options.baseUrl,
          options.signal,
          async ({ written, total }) => {
            await options.onProgress?.({
              step: 'generating_tts',
              progress: classroomTtsHeartbeatProgress(written, total),
              message: `Generating TTS audio (${written}/${total})`,
              scenesGenerated: scenes.length,
              totalScenes: scenes.length,
            });
          },
          options.ttsConfig,
        ));
      } catch (err) {
        if (isAbortError(err)) throw err;
        log.warn('TTS generation phase failed, continuing:', err);
        ttsCoverage = { written: 0, total: countNarratableSpeechActions(scenes) };
        ttsFailureWarning = TTS_PHASE_FAILED_WARNING;
      }
    }
    const warning = [
      ttsResultWarning(ttsCoverage, ttsFailureWarning),
      withoutQuiz && 'The model wrote no usable quiz for this lesson, so it ends without one.',
      bare.size > 0 && `Pages that show only their key points, because the model did not write them in full: ${bare.size}.`,
    ].filter(Boolean).join('; ') || undefined;

    await options.onProgress?.({
      step: 'persisting',
      progress: 98,
      message: 'Persisting classroom data',
      scenesGenerated: scenes.length,
      totalScenes: scenes.length,
    });

    // The id was reserved before media/TTS generation, so the process owns it and
    // this is an ordinary overwrite that replaces the placeholder.
    persisted = await persistClassroom({ id: stageId, stage, scenes }, options.baseUrl);

    log.info(`Classroom persisted: ${persisted.id}, URL: ${persisted.url}`);

    await options.onProgress?.({
      step: 'completed',
      progress: 100,
      message: warning ?? 'Classroom generation completed',
      scenesGenerated: persisted.scenes.length,
      totalScenes: persisted.scenes.length,
    });

    return {
      id: persisted.id,
      resolvedModel: resolvedConfiguration.resolvedModel,
      modelSnapshot: resolvedConfiguration.modelSnapshot,
      stageModels: {'generate-classroom': resolvedConfiguration.resolvedModel},
      url: persisted.url,
      stage: persisted.stage,
      scenes: persisted.scenes,
      scenesCount: persisted.scenes.length,
      createdAt: persisted.createdAt,
      ...(ttsCoverage ? { ttsCoverage } : {}),
      ...(warning ? { warning } : {}),
    };
  } finally {
    try {
      await withClassroomWrite(stageId, () => writeJsonFileAtomic(path.join(CLASSROOMS_DIR, stageId, 'generation-timings.json'), timings.snapshot()));
    } catch { log.warn('Could not retain classroom phase timings'); }
    if (!persisted) {
      await releaseClassroomReservation(stageId);
    }
  }
}
