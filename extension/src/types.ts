// TypeScript view of the report.v1 contract (§7.1). Keep in sync with envlens/models.py.

export type Severity = "error" | "warning" | "info";

export interface Location {
  file: string;
  line: number; // 1-based
  column: number; // 0-based
  end_line: number;
  end_column: number;
  cell_index?: number;
}

export interface Finding {
  id: string;
  rule_id: string;
  severity: Severity;
  confidence: "certain" | "likely" | "possible";
  title: string;
  explain: string;
  sign: string;
  evidence: string[];
  location: Location | null;
  contexts: string[];
  interpreter_ref: string | null;
  fix_plan_ref: string | null;
  alternative_plan_refs: string[];
  suppressed: boolean;
  source: string;
  data: Record<string, unknown>;
}

export interface FixStep {
  description: string;
  argv: string[];
  kind: "command" | "editor" | "builtin";
  cwd: string | null;
  shell_rendered: Partial<Record<"pwsh" | "cmd" | "posix" | "fish", string>>;
  undo_argv: string[];
  undo_rendered: Partial<Record<"pwsh" | "cmd" | "posix" | "fish", string>>;
  verify: Record<string, string>;
  editor_action: string | null;
  builtin_action: string | null;
  builtin_args: Record<string, string>;
}

export interface FixPlan {
  ref: string;
  target_interpreter_ref: string | null;
  title: string;
  steps: FixStep[];
  requires_restart: string[];
  risk: "low" | "medium" | "high";
  manager: string;
  finding_ids: string[];
  alternative: boolean;
  note: string;
  after: string;
}

export interface Interpreter {
  ref: string;
  path: string;
  real_path: string;
  version: string;
  kind: string;
  manager: string;
  health: string;
  prefix: string;
  mode: string;
  name: string;
}

export interface RunContext {
  id: string;
  interpreter_ref: string | null;
  source: string;
  confidence: string;
  path: string;
  detail: string;
}

export interface Report {
  schema: string;
  engine_version: string;
  rulepack_version: string;
  run_id: string;
  mode: "full" | "static" | "limited";
  simulated: boolean;
  root: string;
  project_name: string;
  summary: Record<Severity, number>;
  contexts: RunContext[];
  interpreters: Interpreter[];
  findings: Finding[];
  fix_plans: FixPlan[];
  errors: { id: string; message: string; detail: string }[];
  timings: Record<string, number>;
  analysis: Record<string, unknown>;
}

export interface FixOutcome {
  status: "ok" | "failed" | "aborted" | "cancelled" | "nothing-to-do";
  finding_id: string | null;
  message: string;
  steps: { description: string; status: string; stderr_tail: string }[];
  snapshot: string | null;
  undo_rendered: Partial<Record<string, string>>;
  editor_actions: { action: string; args: Record<string, string>; description: string }[];
  requires_restart: string[];
}
