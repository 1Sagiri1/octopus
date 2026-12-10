import { buildAuthHeaders } from './auth';

export interface SnapshotSummary {
  id: number;
  project_id: number;
  trigger_type: string;
  git_commit_hash: string | null;
  dbt_version: string | null;
  manifest_schema_version: string | null;
  has_manifest: boolean;
  has_catalog: boolean;
  has_run_results: boolean;
  status: string;
  stats_json: {
    model_count?: number;
    column_count?: number;
    source_count?: number;
    edge_count?: number;
    error_count?: number;
    model_doc_coverage?: number;
    column_doc_coverage?: number;
    layer_counts?: Record<string, number>;
    domain_counts?: Record<string, number>;
  };
  parse_errors_json: Array<{ file_path: string; message: string; severity: string }>;
  created_by: string;
  created_at: string;
}

export interface DbtProject {
  id: number;
  name: string;
  description: string;
  adapter_type: string;
  superset_database_id: number | null;
  connector_type: string;
  local_path: string | null;
  active_snapshot_id: number | null;
  created_at: string;
  updated_at: string;
  active_snapshot: SnapshotSummary | null;
}

export interface CatalogOverview {
  project_id: number;
  snapshot_id: number;
  model_count: number;
  column_count: number;
  source_count: number;
  edge_count: number;
  model_doc_coverage: number;
  column_doc_coverage: number;
  layers: Array<{ name: string; reuse_priority: number; count: number }>;
  domains: Array<{ name: string; count: number }>;
}

export interface DbtColumn {
  id: number;
  name: string;
  ordinal_position: number;
  data_type: string;
  description: string;
  tests_json: string[];
  tags_json: string[];
  is_pk_like: boolean;
  is_nullable: boolean;
  is_sensitive: boolean;
  source_origin: string;
}

export interface DatasetMapping {
  id: number;
  project_id: number;
  model_unique_id: string;
  superset_database_id: number | null;
  superset_dataset_id: number | null;
  superset_table_name: string;
  status: string;
  confidence: number;
  locked_columns_json: string[];
}

export interface ModelSummary {
  id: number;
  unique_id: string;
  name: string;
  database_name: string;
  schema_name: string;
  alias: string;
  relation_fqn: string;
  materialized: string;
  warehouse_layer: string;
  reuse_priority: number;
  business_domain: string;
  description: string;
  original_file_path: string;
  tags_json: string[];
  last_run_status: string | null;
  source_origin: string;
  column_count: number;
  mapping_status: string;
  superset_dataset_id: number | null;
}

export interface ModelDetail extends ModelSummary {
  meta_json: Record<string, unknown>;
  tests_json: Array<Record<string, unknown>>;
  stats_json: Record<string, unknown>;
  last_run_seconds: number | null;
  synced_at: string;
  columns: DbtColumn[];
  mapping: DatasetMapping | null;
}

export interface LineageNode {
  unique_id: string;
  node_type: string;
  name: string;
  warehouse_layer: string;
  business_domain: string;
  description: string;
  depth: number;
  direction: 'upstream' | 'center' | 'downstream';
}

export interface LineageEdge {
  upstream_unique_id: string;
  downstream_unique_id: string;
  edge_type: string;
  confidence: string;
}

export interface LineageGraph {
  center_unique_id: string;
  nodes: LineageNode[];
  edges: LineageEdge[];
}

export interface LayerRule {
  id?: number;
  name: string;
  description: string;
  match_type: string;
  match_pattern: string;
  rule_order: number;
  reuse_priority: number;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: buildAuthHeaders(init?.headers as Record<string, string> | undefined),
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      // ignore json parse errors
    }
    throw new Error(detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

export const dbtApi = {
  listProjects: () => request<DbtProject[]>('/api/v1/dbt/projects'),
  createProject: (payload: {
    name: string;
    description: string;
    adapter_type: string;
    connector_type?: string;
    local_path?: string | null;
    superset_database_id?: number | null;
  }) =>
    request<DbtProject>('/api/v1/dbt/projects', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  updateProject: (
    projectId: number,
    payload: {
      description?: string;
      connector_type?: string;
      local_path?: string | null;
      superset_database_id?: number | null;
    },
  ) =>
    request<DbtProject>(`/api/v1/dbt/projects/${projectId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  syncLocalDirectory: (projectId: number, localPath?: string) =>
    request<SnapshotSummary>(`/api/v1/dbt/projects/${projectId}/sync/local`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(localPath ? { local_path: localPath } : {}),
    }),
  deleteProject: (projectId: number) =>
    request<void>(`/api/v1/dbt/projects/${projectId}`, { method: 'DELETE' }),
  uploadArtifacts: (projectId: number, files: File[], gitCommitHash?: string) => {
    const form = new FormData();
    files.forEach((f) => form.append('files', f));
    if (gitCommitHash) form.append('git_commit_hash', gitCommitHash);
    return request<SnapshotSummary>(`/api/v1/dbt/projects/${projectId}/artifacts/upload`, {
      method: 'POST',
      body: form,
    });
  },
  listSnapshots: (projectId: number) =>
    request<SnapshotSummary[]>(`/api/v1/dbt/projects/${projectId}/snapshots`),
  getOverview: (projectId: number) =>
    request<CatalogOverview>(`/api/v1/dbt/projects/${projectId}/overview`),
  listModels: (projectId: number, params: { q?: string; layer?: string; domain?: string }) => {
    const sp = new URLSearchParams();
    if (params.q) sp.set('q', params.q);
    if (params.layer) sp.set('layer', params.layer);
    if (params.domain) sp.set('domain', params.domain);
    return request<ModelSummary[]>(`/api/v1/dbt/projects/${projectId}/models?${sp.toString()}`);
  },
  getModelDetail: (projectId: number, uniqueId: string) =>
    request<ModelDetail>(`/api/v1/dbt/projects/${projectId}/models/${encodeURIComponent(uniqueId)}`),
  getModelLineage: (projectId: number, uniqueId: string, depth = 3) =>
    request<LineageGraph>(
      `/api/v1/dbt/projects/${projectId}/models/${encodeURIComponent(uniqueId)}/lineage?depth=${depth}`,
    ),
  bindMapping: (
    projectId: number,
    uniqueId: string,
    payload: { superset_dataset_id: number; superset_table_name: string },
  ) =>
    request<DatasetMapping>(
      `/api/v1/dbt/projects/${projectId}/mappings/${encodeURIComponent(uniqueId)}`,
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      },
    ),
  getLayerRules: (projectId: number) =>
    request<LayerRule[]>(`/api/v1/dbt/projects/${projectId}/layer-rules`),
  putLayerRules: (projectId: number, rules: LayerRule[]) =>
    request<LayerRule[]>(`/api/v1/dbt/projects/${projectId}/layer-rules`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(rules),
    }),
};
