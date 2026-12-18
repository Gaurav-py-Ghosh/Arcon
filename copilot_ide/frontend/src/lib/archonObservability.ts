import type { JuryEvent } from '@/app/components/architect/JuryPanel';

export type LiveChannel = 'PHASE_B' | 'TOOL' | 'VALIDATOR' | 'ADK_JURY' | 'TALLY' | 'ROUTER' | 'SYSTEM';
export type StageStatus = 'idle' | 'running' | 'tool_call' | 'retrying' | 'passed' | 'done' | 'error';
export type StepKind = 'llm' | 'deterministic' | 'tool' | 'juror';

export interface TokenUsage {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  reasoning_tokens?: number;
  cached_tokens?: number;
}

export interface LangSmithMeta {
  enabled: boolean;
  project?: string;
  trace_id?: string | null;
  url?: string | null;
}

export interface StepTelemetryRecord {
  id: string;
  step: string;
  agent: string;
  channel: LiveChannel;
  kind: StepKind;
  provider?: string;
  model?: string;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  reasoningTokens: number;
  cachedTokens: number;
  durationMs: number;
  attempts?: number;
  status: string;
  summary: string;
  offsetMs: number;
}

export interface BackendTraceEvent {
  type: 'trace';
  offset_ms?: number;
  channel: string;
  agent: string;
  hook: string;
  message: string;
  level?: 'info' | 'success' | 'warn' | 'error';
  agent_id?: string;
  status?: StageStatus;
  tokens?: TokenUsage;
  duration_ms?: number;
  model?: string;
  provider?: string;
  attempts?: number;
  step_kind?: StepKind;
  langsmith?: LangSmithMeta;
  tool?: {
    name: string;
    kind: string;
    caller: string;
    args: string;
    latency_ms: number;
    summary: string;
  };
  state?: Record<string, unknown>;
}

export type StreamEvent = JuryEvent | BackendTraceEvent;

export interface LiveLogEntry {
  id: string;
  offsetMs: number;
  channel: LiveChannel;
  agent: string;
  hook: string;
  message: string;
  level: 'info' | 'success' | 'warn' | 'error';
  tokens?: TokenUsage;
  durationMs?: number;
  model?: string;
}

export interface LiveToolCall {
  id: string;
  offsetMs: number;
  name: string;
  kind: string;
  caller: string;
  args: string;
  latencyMs: number;
  summary: string;
}

export interface LiveAgentCard {
  id: string;
  name: string;
  group: 'pipeline' | 'juror';
  role: string;
  status: StageStatus;
  action: string;
  seconds?: number;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  durationMs?: number;
  model?: string;
  provider?: string;
  calls: number;
}

export interface LiveJobStateSnapshot {
  job_id: string;
  kind: 'jury' | 'plain';
  project_name: string;
  round: number;
  generator_models: string;
  requirements: string;
  style: string;
  nodes: string;
  edges: string;
  orphans: string;
  coverage_pct: string;
  excluded_families: string;
  cp1: string;
  cp2: string;
  verdict: string;
  trace_path: string;
}

export interface LiveObservabilityTotals {
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  reasoningTokens: number;
  cachedTokens: number;
  llmCalls: number;
  toolCalls: number;
}

export interface LiveObservabilityState {
  jobId: string;
  kind: 'jury' | 'plain';
  running: boolean;
  startedAt: number;
  endedAt?: number;
  elapsedMs: number;
  stageLabel: string;
  error?: string;
  logs: LiveLogEntry[];
  tools: LiveToolCall[];
  steps: StepTelemetryRecord[];
  totals: LiveObservabilityTotals;
  langsmith: LangSmithMeta;
  agents: LiveAgentCard[];
  state: LiveJobStateSnapshot;
}

const BASE_AGENTS: LiveAgentCard[] = [
  { id: 'normalizer', name: 'SRS Normalizer', group: 'pipeline', role: 'Phase B · ISO 25010', status: 'idle', action: 'Queued', inputTokens: 0, outputTokens: 0, totalTokens: 0, calls: 0 },
  { id: 'atam', name: 'ATAM Pattern Matcher', group: 'pipeline', role: 'Deterministic · 20 patterns', status: 'idle', action: 'Queued', inputTokens: 0, outputTokens: 0, totalTokens: 0, calls: 0 },
  { id: 'nodes', name: 'Node Generator', group: 'pipeline', role: 'Pass 1 · Components', status: 'idle', action: 'Queued', inputTokens: 0, outputTokens: 0, totalTokens: 0, calls: 0 },
  { id: 'edges', name: 'Edge Generator', group: 'pipeline', role: 'Pass 2 · Connections & Tools', status: 'idle', action: 'Queued', inputTokens: 0, outputTokens: 0, totalTokens: 0, calls: 0 },
  { id: 'validator', name: 'Graph Validator', group: 'pipeline', role: 'Deterministic · Citations/Orphans', status: 'idle', action: 'Queued', inputTokens: 0, outputTokens: 0, totalTokens: 0, calls: 0 },
  { id: 'jury', name: 'ADK ParallelAgent Jury', group: 'pipeline', role: 'Google ADK · Blind Panel', status: 'idle', action: 'Awaiting draft', inputTokens: 0, outputTokens: 0, totalTokens: 0, calls: 0 },
  { id: 'tally', name: 'Deterministic Tally', group: 'pipeline', role: 'Python Majority & Router', status: 'idle', action: 'Awaiting verdicts', inputTokens: 0, outputTokens: 0, totalTokens: 0, calls: 0 },
];

export function initialLiveObservability(jobId: string, kind: 'jury' | 'plain'): LiveObservabilityState {
  const now = Date.now();
  return {
    jobId,
    kind,
    running: true,
    startedAt: now,
    elapsedMs: 0,
    stageLabel: `Connected to ArcGen job ${jobId} (SSE stream live)…`,
    logs: [
      {
        id: 'log-0',
        offsetMs: 0,
        channel: 'SYSTEM',
        agent: 'ArcGen Service',
        hook: 'POST /api/arcgen/jobs',
        message: `Started real backend job ${jobId} (mode=${kind}). Listening to SSE stream…`,
        level: 'info',
      },
    ],
    tools: [],
    steps: [],
    totals: {
      inputTokens: 0,
      outputTokens: 0,
      totalTokens: 0,
      reasoningTokens: 0,
      cachedTokens: 0,
      llmCalls: 0,
      toolCalls: 0,
    },
    langsmith: { enabled: false },
    agents: BASE_AGENTS.map(a => ({ ...a })),
    state: {
      job_id: jobId,
      kind,
      project_name: '—',
      round: 1,
      generator_models: '—',
      requirements: '—',
      style: '—',
      nodes: '—',
      edges: '—',
      orphans: '—',
      coverage_pct: '—',
      excluded_families: '—',
      cp1: '—',
      cp2: '—',
      verdict: 'running',
      trace_path: '—',
    },
  };
}

function normalizeChannel(ch: string): LiveChannel {
  const valid: LiveChannel[] = ['PHASE_B', 'TOOL', 'VALIDATOR', 'ADK_JURY', 'TALLY', 'ROUTER', 'SYSTEM'];
  return (valid.includes(ch as LiveChannel) ? ch : 'SYSTEM') as LiveChannel;
}

function upsertAgent(agents: LiveAgentCard[], patch: LiveAgentCard): LiveAgentCard[] {
  const idx = agents.findIndex(a => a.id === patch.id);
  if (idx === -1) return [...agents, patch];
  const next = [...agents];
  next[idx] = { ...next[idx], ...patch };
  return next;
}

function updateAgentStatus(
  agents: LiveAgentCard[],
  id: string,
  status: StageStatus,
  action: string,
  seconds?: number,
  extra?: { tokens?: TokenUsage; durationMs?: number; model?: string; provider?: string; countCall?: boolean },
): LiveAgentCard[] {
  return agents.map(a => {
    if (a.id !== id) return a;
    const inT = extra?.tokens?.input_tokens ?? 0;
    const outT = extra?.tokens?.output_tokens ?? 0;
    const totT = extra?.tokens?.total_tokens ?? (inT + outT);
    const hasStats = extra?.durationMs !== undefined || extra?.tokens !== undefined;
    return {
      ...a,
      status,
      action,
      seconds: seconds ?? a.seconds,
      inputTokens: a.inputTokens + inT,
      outputTokens: a.outputTokens + outT,
      totalTokens: a.totalTokens + totT,
      durationMs: extra?.durationMs !== undefined ? (a.durationMs ?? 0) + extra.durationMs : a.durationMs,
      model: extra?.model || a.model,
      provider: extra?.provider || a.provider,
      calls: hasStats && extra?.countCall !== false ? a.calls + 1 : a.calls,
    };
  });
}

export function liveObservabilityReducer(
  prev: LiveObservabilityState,
  event: StreamEvent,
): LiveObservabilityState {
  const elapsedMs = Date.now() - prev.startedAt;
  const pushLog = (
    channel: LiveChannel,
    agent: string,
    hook: string,
    message: string,
    level: 'info' | 'success' | 'warn' | 'error' = 'info',
    offsetOverride?: number,
    meta?: { tokens?: TokenUsage; durationMs?: number; model?: string },
  ): LiveLogEntry[] => [
    ...prev.logs,
    {
      id: `log-${prev.logs.length + 1}`,
      offsetMs: offsetOverride ?? elapsedMs,
      channel,
      agent,
      hook,
      message,
      level,
      ...(meta?.tokens ? { tokens: meta.tokens } : {}),
      ...(meta?.durationMs !== undefined ? { durationMs: meta.durationMs } : {}),
      ...(meta?.model ? { model: meta.model } : {}),
    },
  ];

  if (event.type === 'trace') {
    const offsetMs = typeof event.offset_ms === 'number' ? event.offset_ms : elapsedMs;
    const ch = normalizeChannel(event.channel);
    const hasTokens = Boolean(
      event.tokens &&
        ((event.tokens.input_tokens || 0) > 0 ||
          (event.tokens.output_tokens || 0) > 0 ||
          (event.tokens.total_tokens || 0) > 0),
    );
    const isCompletedStep =
      event.duration_ms !== undefined &&
      (event.status === 'done' || event.status === 'passed' || event.status === 'retrying' || event.status === 'error' || hasTokens);

    let agents = prev.agents;
    if (event.agent_id && event.status) {
      agents = updateAgentStatus(
        agents,
        event.agent_id,
        event.status,
        event.message,
        undefined,
        isCompletedStep
          ? {
              tokens: event.tokens,
              durationMs: event.duration_ms,
              model: event.model,
              provider: event.provider,
              countCall: true,
            }
          : undefined,
      );
    }
    const tools = event.tool
      ? [
          ...prev.tools,
          {
            id: `tool-${prev.tools.length + 1}`,
            offsetMs,
            name: event.tool.name,
            kind: event.tool.kind,
            caller: event.tool.caller,
            args: event.tool.args,
            latencyMs: event.tool.latency_ms,
            summary: event.tool.summary,
          },
        ]
      : prev.tools;

    let steps = prev.steps;
    let totals = prev.totals;
    if (isCompletedStep) {
      const inT = event.tokens?.input_tokens ?? 0;
      const outT = event.tokens?.output_tokens ?? 0;
      const totT = event.tokens?.total_tokens ?? (inT + outT);
      const reasT = event.tokens?.reasoning_tokens ?? 0;
      const cacheT = event.tokens?.cached_tokens ?? 0;
      const kind: StepKind = event.step_kind ?? (hasTokens ? 'llm' : event.tool ? 'tool' : 'deterministic');
      steps = [
        ...steps,
        {
          id: `step-${steps.length + 1}`,
          step: event.hook,
          agent: event.agent,
          channel: ch,
          kind,
          provider: event.provider,
          model: event.model,
          inputTokens: inT,
          outputTokens: outT,
          totalTokens: totT,
          reasoningTokens: reasT,
          cachedTokens: cacheT,
          durationMs: event.duration_ms ?? 0,
          attempts: event.attempts,
          status: event.status ?? 'done',
          summary: event.message,
          offsetMs,
        },
      ];
      totals = {
        inputTokens: totals.inputTokens + inT,
        outputTokens: totals.outputTokens + outT,
        totalTokens: totals.totalTokens + totT,
        reasoningTokens: totals.reasoningTokens + reasT,
        cachedTokens: totals.cachedTokens + cacheT,
        llmCalls: totals.llmCalls + (kind === 'llm' ? 1 : 0),
        toolCalls: totals.toolCalls + (event.tool ? 1 : 0),
      };
    } else if (event.tool) {
      totals = { ...totals, toolCalls: totals.toolCalls + 1 };
    }

    const nextState = { ...prev.state };
    if (event.state) {
      for (const [k, v] of Object.entries(event.state)) {
        if (k === 'generator_models' && Array.isArray(v)) nextState.generator_models = v.join(', ');
        else if (k === 'round' && typeof v === 'number') nextState.round = v;
        else if (k in nextState) (nextState as Record<string, unknown>)[k] = String(v);
      }
    }
    return {
      ...prev,
      elapsedMs: Math.max(prev.elapsedMs, offsetMs),
      langsmith: event.langsmith ? { ...prev.langsmith, ...event.langsmith } : prev.langsmith,
      logs: pushLog(ch, event.agent, event.hook, event.message, event.level ?? 'info', offsetMs, {
        tokens: event.tokens,
        durationMs: event.duration_ms,
        model: event.model,
      }),
      tools,
      steps,
      totals,
      agents,
      state: nextState,
    };
  }

  switch (event.type) {
    case 'stage':
      return {
        ...prev,
        elapsedMs,
        stageLabel: event.message,
        logs: pushLog('SYSTEM', 'Pipeline', 'stage', event.message),
      };

    case 'panel': {
      let agents = updateAgentStatus(
        prev.agents,
        'jury',
        'running',
        `Sitting ${event.checkpoint} (attempt ${event.attempt}) · ${event.jurors.length} jurors`,
      );
      for (const seat of event.jurors) {
        const existing = agents.find(a => a.id === `juror:${seat.seat}`);
        agents = upsertAgent(agents, {
          id: `juror:${seat.seat}`,
          name: `${seat.seat} · ${seat.model}`,
          group: 'juror',
          role: `ADK LlmAgent · family=${seat.family}`,
          status: 'running',
          action: `Judging ${event.checkpoint} (attempt ${event.attempt})…`,
          inputTokens: existing?.inputTokens ?? 0,
          outputTokens: existing?.outputTokens ?? 0,
          totalTokens: existing?.totalTokens ?? 0,
          durationMs: existing?.durationMs,
          model: seat.model,
          calls: existing?.calls ?? 0,
        });
      }
      const replacedText = event.replaced?.length
        ? ` · swapped ${event.replaced.map(r => `${r.model} → ${r.by}`).join(', ')}`
        : '';
      return {
        ...prev,
        elapsedMs,
        stageLabel: `ADK Bias Jury judging ${event.checkpoint} (${event.jurors.length} jurors)`,
        agents,
        state: {
          ...prev.state,
          excluded_families: event.excluded_families.join(', ') || 'none',
        },
        logs: pushLog(
          'ADK_JURY',
          'ADK ParallelAgent',
          `panel.${event.checkpoint}`,
          `Seated ${event.jurors.length} juror(s) for ${event.checkpoint} attempt ${event.attempt}${replacedText}.`,
        ),
      };
    }

    case 'verdict': {
      const v = event.verdict;
      const jurorId = `juror:${v.juror}`;
      const passedCount = v.answers.filter(a => a.passed).length;
      const failedCount = v.answers.filter(a => !a.passed && a.counted).length;
      const status: StageStatus = !v.ok ? 'error' : failedCount > 0 ? 'retrying' : 'passed';
      const action = !v.ok
        ? `Abstained: ${v.error ?? 'unusable output'}`
        : `${event.checkpoint}: ${passedCount} yes, ${failedCount} no (${v.seconds.toFixed(1)}s)`;
      const inT = v.input_tokens ?? 0;
      const outT = v.output_tokens ?? 0;
      const totT = v.total_tokens ?? (inT + outT);
      const reasT = v.reasoning_tokens ?? 0;
      const cacheT = v.cached_tokens ?? 0;
      const durMs = v.duration_ms ?? Math.round((v.seconds ?? 0) * 1000);
      const existing = prev.agents.find(a => a.id === jurorId);
      const agents = upsertAgent(prev.agents, {
        id: jurorId,
        name: `${v.juror} · ${v.model}`,
        group: 'juror',
        role: `ADK LlmAgent · family=${v.family}`,
        status,
        action,
        seconds: v.seconds,
        inputTokens: (existing?.inputTokens ?? 0) + inT,
        outputTokens: (existing?.outputTokens ?? 0) + outT,
        totalTokens: (existing?.totalTokens ?? 0) + totT,
        durationMs: (existing?.durationMs ?? 0) + durMs,
        model: v.model,
        provider: v.provider,
        calls: (existing?.calls ?? 0) + 1,
      });
      const jurorStep: StepTelemetryRecord = {
        id: `step-${prev.steps.length + 1}`,
        step: `${v.juror} · ${event.checkpoint}`,
        agent: `${v.juror} (${v.model})`,
        channel: 'ADK_JURY',
        kind: 'juror',
        provider: v.provider,
        model: v.model,
        inputTokens: inT,
        outputTokens: outT,
        totalTokens: totT,
        reasoningTokens: reasT,
        cachedTokens: cacheT,
        durationMs: durMs,
        attempts: v.attempts,
        status,
        summary: v.ok ? `${passedCount} yes / ${failedCount} no` : (v.error ?? 'abstained'),
        offsetMs: elapsedMs,
      };
      const totals: LiveObservabilityTotals = {
        inputTokens: prev.totals.inputTokens + inT,
        outputTokens: prev.totals.outputTokens + outT,
        totalTokens: prev.totals.totalTokens + totT,
        reasoningTokens: prev.totals.reasoningTokens + reasT,
        cachedTokens: prev.totals.cachedTokens + cacheT,
        llmCalls: prev.totals.llmCalls + 1,
        toolCalls: prev.totals.toolCalls,
      };
      const cites = v.answers.flatMap(a => a.cited).filter(Boolean).slice(0, 6);
      const citeNote = cites.length ? ` · cited [${cites.join(', ')}]` : '';
      return {
        ...prev,
        elapsedMs,
        agents,
        steps: [...prev.steps, jurorStep],
        totals,
        logs: pushLog(
          'ADK_JURY',
          `${v.juror} (${v.model})`,
          `verdict.${event.checkpoint}`,
          v.ok
            ? `${v.model} returned ${passedCount} yes / ${failedCount} no on ${event.checkpoint} in ${v.seconds.toFixed(1)}s${citeNote}.`
            : `${v.model} abstained on ${event.checkpoint} (${v.seconds.toFixed(1)}s): ${v.error ?? 'error'}`,
          !v.ok ? 'warn' : failedCount > 0 ? 'warn' : 'success',
          undefined,
          { tokens: totT > 0 ? { input_tokens: inT, output_tokens: outT, total_tokens: totT } : undefined, durationMs: durMs, model: v.model },
        ),
      };
    }

    case 'checkpoint': {
      const r = event.result;
      const key = r.checkpoint === 'normalization' ? 'cp1' : 'cp2';
      return {
        ...prev,
        elapsedMs,
        agents: updateAgentStatus(
          prev.agents,
          'tally',
          r.passed ? 'passed' : 'retrying',
          `${r.checkpoint} ${r.passed ? 'PASSED' : 'FAILED'} (${r.voting_jurors} voters)`,
        ),
        state: {
          ...prev.state,
          [key]: `${r.passed ? 'PASS' : 'FAIL'} (${r.voting_jurors} voters)`,
        },
        logs: pushLog(
          'TALLY',
          'Deterministic Tally',
          `checkpoint.${r.checkpoint}`,
          `${r.checkpoint} attempt ${r.attempt}: ${r.passed ? 'PASSED' : 'FAILED'} (${r.voting_jurors} voting jurors)${r.routes.length ? ` · routes: ${r.routes.join(', ')}` : ''}.`,
          r.passed ? 'success' : 'warn',
        ),
      };
    }

    case 'iteration': {
      const rec = event.record;
      return {
        ...prev,
        elapsedMs,
        state: {
          ...prev.state,
          project_name: rec.graph.project_name || prev.state.project_name,
          round: rec.version,
          style: rec.style,
          nodes: String(rec.graph.nodes.length),
          edges: String(rec.graph.edges.length),
        },
        logs: pushLog(
          'ROUTER',
          'ArcGen Generator',
          `iteration.v${rec.version}`,
          `Published draft v${rec.version} (${rec.style}): ${rec.graph.nodes.length} nodes, ${rec.graph.edges.length} edges (reason: ${rec.reason}).`,
          'info',
        ),
      };
    }

    case 'complete': {
      const verdict = event.result?.jury?.verdict ?? 'DONE';
      const rawTel = (event.result?.telemetry ?? event.result?.jury?.telemetry) as
        | {
            total_input_tokens?: number;
            total_output_tokens?: number;
            total_tokens?: number;
            total_reasoning_tokens?: number;
            total_cached_tokens?: number;
            total_llm_calls?: number;
            langsmith?: LangSmithMeta;
            steps?: Array<{
              id?: string;
              step?: string;
              agent?: string;
              channel?: string;
              kind?: StepKind;
              provider?: string;
              model?: string;
              input_tokens?: number;
              output_tokens?: number;
              total_tokens?: number;
              reasoning_tokens?: number;
              cached_tokens?: number;
              duration_ms?: number;
              attempts?: number;
              status?: string;
              summary?: string;
              offset_ms?: number;
            }>;
          }
        | undefined;
      const totals: LiveObservabilityTotals = rawTel
        ? {
            inputTokens: Math.max(prev.totals.inputTokens, rawTel.total_input_tokens ?? 0),
            outputTokens: Math.max(prev.totals.outputTokens, rawTel.total_output_tokens ?? 0),
            totalTokens: Math.max(prev.totals.totalTokens, rawTel.total_tokens ?? 0),
            reasoningTokens: Math.max(prev.totals.reasoningTokens, rawTel.total_reasoning_tokens ?? 0),
            cachedTokens: Math.max(prev.totals.cachedTokens, rawTel.total_cached_tokens ?? 0),
            llmCalls: Math.max(prev.totals.llmCalls, rawTel.total_llm_calls ?? 0),
            toolCalls: prev.totals.toolCalls,
          }
        : prev.totals;
      const steps: StepTelemetryRecord[] =
        prev.steps.length > 0 || !rawTel?.steps?.length
          ? prev.steps
          : rawTel.steps.map((s, idx) => ({
              id: s.id || `step-${idx + 1}`,
              step: s.step || `Step ${idx + 1}`,
              agent: s.agent || 'ArcGen',
              channel: normalizeChannel(s.channel || 'PHASE_B'),
              kind: s.kind || 'deterministic',
              provider: s.provider,
              model: s.model,
              inputTokens: s.input_tokens ?? 0,
              outputTokens: s.output_tokens ?? 0,
              totalTokens: s.total_tokens ?? 0,
              reasoningTokens: s.reasoning_tokens ?? 0,
              cachedTokens: s.cached_tokens ?? 0,
              durationMs: s.duration_ms ?? 0,
              attempts: s.attempts,
              status: s.status || 'done',
              summary: s.summary || '',
              offsetMs: s.offset_ms ?? 0,
            }));
      return {
        ...prev,
        running: false,
        endedAt: Date.now(),
        elapsedMs,
        stageLabel: `Complete · verdict=${verdict}`,
        totals,
        steps,
        langsmith: rawTel?.langsmith ? { ...prev.langsmith, ...rawTel.langsmith } : prev.langsmith,
        state: {
          ...prev.state,
          verdict,
          project_name: event.result.project_name || prev.state.project_name,
          style: event.result.style || prev.state.style,
          nodes: String(event.result.nodes?.length ?? prev.state.nodes),
          edges: String(event.result.edges?.length ?? prev.state.edges),
        },
        logs: pushLog(
          'SYSTEM',
          'ArcGen Service',
          'sse.complete',
          `Job ${prev.jobId} completed in ${(elapsedMs / 1000).toFixed(1)}s (verdict: ${verdict}, ${totals.totalTokens.toLocaleString()} tok).`,
          verdict === 'PASS' || verdict === 'DONE' ? 'success' : 'warn',
        ),
      };
    }

    case 'error':
      return {
        ...prev,
        running: false,
        endedAt: Date.now(),
        elapsedMs,
        error: event.detail,
        stageLabel: `Error: ${event.detail}`,
        logs: pushLog('SYSTEM', 'ArcGen Service', 'sse.error', event.detail, 'error'),
      };

    default:
      return prev;
  }
}
