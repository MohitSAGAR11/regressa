// Written by fixtures/make_types.py from the pydantic models. Do not edit.

export type Json = string | number | boolean | null | readonly Json[] | { readonly [key: string]: Json };

export interface Analysis {
  readonly score_name: "pass_rate" | "f1" | "precision" | "recall";
  readonly score: Change;
  readonly smallest_detectable_drop: number | null;
  readonly cases: readonly CaseChange[];
  readonly steps: readonly StepChange[];
  readonly blame: Blame | null;
  readonly metrics: Readonly<Record<string, Change>>;
  readonly errored: Readonly<Record<string, number>>;
  readonly verdict: Verdict;
}

export interface AppConfig {
  readonly setup: string | null;
  readonly run: string | null;
  readonly start: string | null;
  readonly url: string | null;
  readonly function: string | null;
  readonly python: string | null;
  readonly cwd: string;
  readonly env: readonly string[];
  readonly set: Readonly<Record<string, string>>;
}

export interface Blame {
  readonly step: string | null;
  readonly reason: string;
  readonly example: Example | null;
}

export interface Case {
  readonly id: string;
  readonly input: Json;
  readonly checks: readonly CheckSpec[];
  readonly must_pass: boolean;
  readonly tags: readonly string[];
  readonly workspace: string | null;
  readonly source: string | null;
}

export interface CaseChange {
  readonly case_id: string;
  readonly must_pass: boolean;
  readonly base_passed: number;
  readonly base_total: number;
  readonly candidate_passed: number;
  readonly candidate_total: number;
  readonly outcome: "lost" | "gained" | "same" | "unknown";
}

export interface Change {
  readonly base: number | null;
  readonly candidate: number | null;
  readonly difference: number | null;
  readonly interval: Interval | null;
}

export interface CheckResult {
  readonly index: number;
  readonly step: string;
  readonly kind: string;
  readonly name: string;
  readonly status: "passed" | "failed" | "errored";
  readonly detail: string;
  readonly counts: Counts | null;
}

export interface CheckSpec {
  readonly kind: string;
  readonly arg: Json;
  readonly at: string | null;
  readonly path: string | null;
  readonly name: string | null;
}

export interface Config {
  readonly app: AppConfig;
  readonly steps: readonly string[];
  readonly cases: readonly string[];
  readonly trials: number;
  readonly score: "pass_rate" | "f1" | "precision" | "recall";
  readonly allowed_drop: number;
  readonly limits: Limits;
  readonly record: RecordConfig | null;
  readonly judge: JudgeConfig | null;
  readonly docker: DockerConfig | null;
}

export interface Counts {
  readonly matched: number;
  readonly extra: number;
  readonly missed: number;
}

export interface DockerConfig {
  readonly image: string;
  readonly memory_mb: number;
  readonly cpus: number;
  readonly pids: number;
  readonly network: boolean;
}

export interface ErrorEvent {
  readonly kind: "error";
  readonly error: string;
  readonly retryable: boolean;
}

export interface Example {
  readonly case_id: string;
  readonly base_trial: number;
  readonly candidate_trial: number;
  readonly check: CheckResult;
}

export interface Interval {
  readonly low: number;
  readonly high: number;
}

export interface JudgeConfig {
  readonly model: string;
  readonly base_url: string;
  readonly key_env: string;
}

export interface Limits {
  readonly seconds: number;
  readonly parallel: number;
  readonly max_requests: number;
  readonly max_usd: number | null;
}

export interface ModelCallEvent {
  readonly kind: "model_call";
  readonly model: string;
  readonly status: number;
  readonly usage: Usage;
  readonly duration_ms: number;
  readonly request: Json;
  readonly response: Json;
}

export interface RecordConfig {
  readonly upstream: string;
  readonly key_env: string;
  readonly base_url_env: string;
  readonly token_env: string;
  readonly mode: "live" | "replay" | "auto";
}

export interface Run {
  readonly id: string;
  readonly created_at: string;
  readonly config: Config;
  readonly cases: readonly Case[];
  readonly versions: readonly VersionInfo[];
  readonly trials: readonly Trial[];
}

export interface StepChange {
  readonly step: string;
  readonly change: Change;
  readonly base_runs: number;
  readonly candidate_runs: number;
  readonly lost_cases: readonly string[];
  readonly broke: boolean;
}

export interface StepEvent {
  readonly kind: "step";
  readonly step: string;
  readonly output: Json;
}

export interface ToolEvent {
  readonly kind: "tool";
  readonly tool: string;
  readonly args: Json;
  readonly result: Json;
}

export interface Trial {
  readonly key: TrialKey;
  readonly status: "ok" | "failed" | "errored";
  readonly output: Json;
  readonly events: readonly (StepEvent | ToolEvent | UsageEvent | ErrorEvent | ModelCallEvent)[];
  readonly checks: readonly CheckResult[];
  readonly error: string | null;
  readonly duration_ms: number;
  readonly usage: Usage;
}

export interface TrialKey {
  readonly side: "base" | "candidate";
  readonly case_id: string;
  readonly trial: number;
}

export interface Usage {
  readonly requests: number;
  readonly input_tokens: number;
  readonly output_tokens: number;
  readonly usd: number;
}

export interface UsageEvent {
  readonly kind: "usage";
  readonly usage: Usage;
}

export interface Verdict {
  readonly result: "PASS" | "WARN" | "FAIL" | "INVALID";
  readonly reasons: readonly string[];
  readonly exit_code: number;
}

export interface VersionInfo {
  readonly side: "base" | "candidate";
  readonly label: string;
  readonly commit: string | null;
  readonly dirty: boolean;
  readonly env: Readonly<Record<string, string>>;
}

export interface ReportData {
  readonly generated_at: string;
  readonly regressa_version: string;
  readonly run: Run;
  readonly analysis: Analysis;
}
