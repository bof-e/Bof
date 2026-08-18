// Praxis frontend - thin API client for the FastAPI backend.
// Every call to the backend goes through here so the base URL and error
// handling live in exactly one place.

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers:
      init?.body && !(init.body instanceof FormData)
        ? { "Content-Type": "application/json", ...(init?.headers || {}) }
        : init?.headers,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || detail;
    } catch {
      // ignore - non-JSON error body
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

// ---- Types (mirrors the FastAPI response shapes we actually use) --------

export const TASK_TYPES = [
  "analyse_donnees",
  "reponse_ao",
  "rapport_evaluation",
  "planification",
  "recherche",
  "redaction",
  "autre",
] as const;
export type TaskType = (typeof TASK_TYPES)[number];

export const TASK_TYPE_LABELS: Record<TaskType, string> = {
  analyse_donnees: "Analyse de données",
  reponse_ao: "Réponse à appel d'offres",
  rapport_evaluation: "Rapport d'évaluation",
  planification: "Planification",
  recherche: "Recherche",
  redaction: "Rédaction",
  autre: "Autre",
};

export const STATUS_LABELS: Record<string, string> = {
  draft: "Brouillon",
  understanding: "Compréhension",
  clarification: "Clarification",
  contextualization: "Contextualisation",
  planning: "Planification",
  plan_validation: "Plan à valider",
  tool_selection: "Sélection des outils",
  execution: "Exécution",
  error_recovery: "Erreur — action requise",
  validation: "Validation",
  deliverable: "Livrable prêt",
  final_validation: "Validation finale",
  deployed: "Livré",
  learning: "Apprentissage",
  abandoned: "Abandonnée",
};

export interface Task {
  id: string;
  title: string;
  raw_request: string;
  objective?: string | null;
  type: TaskType;
  domain?: string | null;
  status: string;
  readiness_score?: number | null;
  autonomy_level?: string | null;
  project_id?: string | null;
  created_at: string;
}

export interface PlanStep {
  type: string;
  name: string;
  is_critical?: boolean;
  strategy?: string;
}

export interface Plan {
  id: string;
  task_id: string;
  version: number;
  status: string;
  steps: PlanStep[];
  checkpoints: number[];
}

export interface ArtifactSummary {
  id: string;
  kind: string;
  format: string;
  version: number;
  produced_by_agent?: string | null;
  created_at: string;
}

export interface DeliverableSummary {
  id: string;
  artifact_id: string;
  validated: boolean;
}

export interface ExecutionSummary {
  id: string;
  step_index: number;
  agent_assigned: string;
  status: string;
  logs: string[];
}

export interface TaskDetail {
  task: Task & { data_sources: { path: string; original_name: string }[] };
  plan: Plan | null;
  artifacts: ArtifactSummary[];
  deliverables: DeliverableSummary[];
  executions: ExecutionSummary[];
}

export interface ExecuteResult {
  task_id: string;
  final_status?: string;
  requires_user_action: boolean;
  user_action: string | null;
  resumed_from_step?: number | null;
  steps_run: Record<string, unknown>[];
  artifacts: { id: string; role: string; kind: string; format: string }[];
  deliverables: { id: string; artifact_id: string; role: string }[];
  validation: { verdict?: string; score?: number } | null;
}

export interface TraceabilityAnswer {
  found: boolean;
  row_id: string;
  message?: string;
  explanation?: string;
  matches?: { variable: string; original_value: unknown; reason: string; action: string }[];
}

// ---- Tasks ---------------------------------------------------------------

export const api = {
  listTasks: (status?: string) =>
    request<Task[]>(`/tasks${status ? `?status=${status}` : ""}`),

  getTask: (id: string) => request<Task>(`/tasks/${id}`),

  getTaskDetail: (id: string) => request<TaskDetail>(`/tasks/${id}/detail`),

  getReadinessModel: (id: string) =>
    request<{
      dimensions: string[];
      critical_dimensions: string[];
      threshold_global: number;
      threshold_critical: number;
      labels: Record<string, string>;
    }>(`/tasks/${id}/readiness-model`),

  createTask: (data: {
    title: string;
    raw_request: string;
    task_type: TaskType;
    objective?: string;
    domain?: string;
  }) => request<Task>("/tasks", { method: "POST", body: JSON.stringify(data) }),

  deleteTask: (id: string) => request<void>(`/tasks/${id}`, { method: "DELETE" }),

  uploadData: (taskId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ data_sources: unknown[] }>(`/tasks/${taskId}/data`, {
      method: "POST",
      body: form,
    });
  },

  updateReadiness: (taskId: string, dimensionScores: Record<string, number>) =>
    request<{
      readiness_score: number;
      is_ready: boolean;
      missing_critical_dimensions: string[];
      clarification_questions: string[];
      new_status: string;
    }>(`/tasks/${taskId}/readiness`, {
      method: "POST",
      body: JSON.stringify({ dimension_scores: dimensionScores }),
    }),

  proposePlan: (taskId: string) =>
    request<{ plan: Plan; missing_info?: string[] }>(`/tasks/${taskId}/plan`, {
      method: "POST",
    }),

  validatePlan: (planId: string, approved: boolean) =>
    request<{ plan: Plan; status: string }>(`/plans/${planId}/validate`, {
      method: "POST",
      body: JSON.stringify({ approved }),
    }),

  executeTask: (taskId: string, force = false) =>
    request<ExecuteResult>(`/tasks/${taskId}/execute${force ? "?force=true" : ""}`, {
      method: "POST",
    }),

  listExecutions: (taskId: string) =>
    request<ExecutionSummary[]>(`/tasks/${taskId}/executions`),

  explainRow: (taskId: string, rowId: string) =>
    request<TraceabilityAnswer>(
      `/tasks/${taskId}/traceability?row_id=${encodeURIComponent(rowId)}`
    ),

  downloadUrl: (artifactId: string) => `${API_BASE}/artifacts/${artifactId}/download`,

  validateDeliverable: (deliverableId: string) =>
    request<DeliverableSummary>(`/deliverables/${deliverableId}/validate`, {
      method: "POST",
    }),
};
