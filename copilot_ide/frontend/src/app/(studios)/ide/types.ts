import { FlowStep } from '../../components/workspace/CodeKnowledgeGraph';


/* -- Interactive Multi-Tab Terminal State --------------------- */
export interface TerminalTab {
  id: string;
  name: string;
  history: Array<{ type: 'input' | 'stdout' | 'stderr' | 'system'; text: string }>;
  commandHistory: string[];
  historyIndex: number;
  input: string;
  cwd: string;
}

export interface RAGSource {
  title: string;
  file: string;
  score: string | number;
  rank: number;
  text: string;
}

export type PermissionMode = 'approval' | 'auto_edit' | 'full_auto';

export interface ToolStepItem {
  tool: string;
  summary: string;
  ok?: boolean;
}

export interface AgentPatchItem {
  path: string;
  name: string;
  operation: 'create' | 'modify';
  before: string;
  after: string;
  summary: string;
  unified_diff?: string;
}

export interface ProposedCommandItem {
  command: string;
  reason?: string;
  executed?: boolean;
  exit_code?: number | null;
}

export interface AgentTurnTelemetry {
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  duration_ms: number;
  llm_calls: number;
  tool_calls: number;
  langsmith?: {
    enabled: boolean;
    project?: string;
    trace_id?: string | null;
    url?: string | null;
  };
}

export interface AgentTurnMeta {
  patches: AgentPatchItem[];
  applied: boolean;
  permission_mode: string;
  undo_id?: string | null;
  proposed_commands?: ProposedCommandItem[];
  conformance?: { score?: number; violations?: unknown[]; cycles?: unknown[] } | null;
  telemetry?: AgentTurnTelemetry | null;
  undone?: boolean;
  rejected?: boolean;
}

export interface AgentMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  rag_sources?: RAGSource[];
  status?: string;
  flowSequence?: string[];
  flowSteps?: FlowStep[];
  toolSteps?: ToolStepItem[];
  agentTurn?: AgentTurnMeta;
  /** Files sent with a user message: the open file (if included) and attached context files */
  context?: { path: string; name: string }[];
  /** The reply was stopped before it finished */
  stopped?: boolean;
}

/* -- Agent edits: proposed for review, or applied and logged so they can be reverted - */
export interface PendingEdit {
  id: string;
  path: string;
  name: string;
  before: string;
  after: string;
  summary: string;
  /** Optional custom handler (used by multi-file healing diff reviews). */
  onDecision?: (keptText: string, accepted: boolean) => void | Promise<void>;
}

export interface AgentEdit extends PendingEdit {
  reverted?: boolean;
}

export interface PendingHealPatch {
  path: string;
  name: string;
  operation: 'modify' | 'create';
  before: string;
  after: string;
  summary: string;
  status: 'pending' | 'applied' | 'rejected' | 'reverted';
}

export interface HealReviewActions {
  acceptFile: (path: string, keptText?: string) => Promise<void>;
  rejectFile: (path: string) => Promise<void>;
  acceptAll: () => Promise<void>;
}

export interface LiveConformanceSummary {
  score: number;
  violations: number;
  cycles: number;
  blueprint: string;
}
