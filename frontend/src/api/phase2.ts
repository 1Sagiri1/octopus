import { buildAuthHeaders } from './auth';
import type { DatasetMapping } from './dbt';

export interface SupersetDatabase {
  id: number;
  database_name: string;
  backend: string;
}

export interface AmbiguousCandidate {
  superset_dataset_id: number;
  database_id: number | null;
  schema: string;
  table_name: string;
}

export interface AutoMatchResult {
  project_id: number;
  scanned_superset_datasets: number;
  auto_matched: number;
  preserved_manual: number;
  ambiguous: number;
  unmatched: number;
  ambiguous_items: Array<{
    model_unique_id: string;
    model_name: string;
    relation_fqn: string;
    candidates: AmbiguousCandidate[];
  }>;
}

export interface WritebackResult {
  project_id: number;
  dry_run: boolean;
  results: Array<{
    model_unique_id: string;
    model_name: string;
    dataset_id: number;
    dry_run: boolean;
    model_description_updated: boolean;
    updated_columns: string[];
    skipped_locked_columns: string[];
  }>;
}

export interface McpToken {
  id: number;
  name: string;
  superset_username: string;
  token_prefix: string;
  is_active: boolean;
  last_used_at: string | null;
  created_at: string;
}

export interface McpTokenCreated extends McpToken {
  token: string;
  client_config_snippet: Record<string, unknown>;
}

export interface McpClientConfigTemplate {
  octopus_mcp_url: string;
  superset_mcp_url: string;
  superset_base_url: string;
  client_config_snippet: Record<string, unknown>;
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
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
      // ignore
    }
    throw new Error(detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

function supersetHeaders(token: string, supersetUrl?: string): HeadersInit {
  const h: Record<string, string> = {
    'Content-Type': 'application/json',
    'X-Superset-Token': token,
  };
  if (supersetUrl && supersetUrl.trim()) {
    h['X-Superset-Url'] = supersetUrl.trim();
  }
  return h;
}

export const supersetApi = {
  listDatabases: (token: string, supersetUrl?: string) =>
    req<SupersetDatabase[]>('/api/v1/superset/databases', {
      headers: supersetHeaders(token, supersetUrl),
    }),
  autoMatch: (projectId: number, token: string, supersetUrl?: string) =>
    req<AutoMatchResult>(`/api/v1/superset/projects/${projectId}/auto-match`, {
      method: 'POST',
      headers: supersetHeaders(token, supersetUrl),
    }),
  createPhysicalDataset: (
    projectId: number,
    modelUniqueId: string,
    token: string,
    supersetUrl?: string,
    databaseId?: number,
  ) =>
    req<DatasetMapping>(
      `/api/v1/superset/projects/${projectId}/models/${encodeURIComponent(modelUniqueId)}/create-dataset`,
      {
        method: 'POST',
        headers: supersetHeaders(token, supersetUrl),
        body: JSON.stringify(databaseId ? { database_id: databaseId } : {}),
      },
    ),
  writeback: (
    projectId: number,
    token: string,
    opts: { dryRun?: boolean; modelUniqueIds?: string[]; supersetUrl?: string },
  ) =>
    req<WritebackResult>(`/api/v1/superset/projects/${projectId}/writeback`, {
      method: 'POST',
      headers: supersetHeaders(token, opts.supersetUrl),
      body: JSON.stringify({
        dry_run: Boolean(opts.dryRun),
        model_unique_ids: opts.modelUniqueIds ?? null,
      }),
    }),
  listMappings: (projectId: number) =>
    req<DatasetMapping[]>(`/api/v1/dbt/projects/${projectId}/mappings`),
  updateLocks: (projectId: number, modelUniqueId: string, lockedColumns: string[]) =>
    req<DatasetMapping>(
      `/api/v1/superset/projects/${projectId}/mappings/${encodeURIComponent(modelUniqueId)}/locks`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ locked_columns_json: lockedColumns }),
      },
    ),
  checkSchemaDrift: (projectId: number, token: string, supersetUrl?: string) =>
    req<{
      project_id: number;
      checked_models: number;
      drifted_models: number;
      items: Array<{
        model_unique_id: string;
        model_name: string;
        superset_dataset_id: number;
        is_drifted: boolean;
        missing_in_db: string[];
        undocumented_in_dbt: string[];
      }>;
    }>(`/api/v1/superset/projects/${projectId}/schema-drift`, {
      method: 'POST',
      headers: supersetHeaders(token, supersetUrl),
    }),
};

export const mcpApi = {
  getClientConfig: () => req<McpClientConfigTemplate>('/api/v1/mcp/client-config'),
  listTokens: () => req<McpToken[]>('/api/v1/mcp/tokens'),
  createToken: (payload: { name: string; superset_username: string }) =>
    req<McpTokenCreated>('/api/v1/mcp/tokens', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  revokeToken: (tokenId: number) =>
    req<void>(`/api/v1/mcp/tokens/${tokenId}`, { method: 'DELETE' }),
};
