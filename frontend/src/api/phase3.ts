import { buildAuthHeaders } from './auth';

export interface GovernedDashboard {
  id: number;
  superset_dashboard_id: number;
  title: string;
  state: 'draft' | 'published' | 'offline';
  drift_status: 'clean' | 'drifted' | 'bypassed';
  drift_details_json: Array<{ type?: string; message: string; missing_columns?: string[] }>;
  current_release_id: number | null;
  release_count: number;
  model_ref_count: number;
  updated_by: string;
  updated_at: string;
}

export interface DashboardReleaseItem {
  id: number;
  version_number: number;
  action: string;
  bound_snapshot_id: number | null;
  prepublish_report_json: Record<string, unknown>;
  created_by: string;
  created_at: string;
}

export interface DashboardModelRefItem {
  id: number;
  superset_chart_id: number | null;
  superset_dataset_id: number | null;
  model_unique_id: string;
  ref_type: string;
  note: string;
}

export interface GovernedDashboardDetail {
  id: number;
  superset_dashboard_id: number;
  title: string;
  state: 'draft' | 'published' | 'offline';
  drift_status: 'clean' | 'drifted' | 'bypassed';
  drift_details_json: Array<{ type?: string; message: string }>;
  current_release_id: number | null;
  updated_by: string;
  updated_at: string;
  releases: DashboardReleaseItem[];
  model_refs: DashboardModelRefItem[];
}

export interface PrepublishCheckReport {
  dashboard_id: number;
  dashboard_title: string;
  passed: boolean;
  blocking_errors: number;
  warnings: number;
  checks: Array<{
    id: string;
    name: string;
    status: 'pass' | 'warn' | 'fail';
    message: string;
  }>;
  model_refs: Array<{
    superset_chart_id: number | null;
    superset_dataset_id: number | null;
    model_unique_id: string;
    ref_type: string;
    note: string;
  }>;
  bound_snapshot_ids: number[];
}

export interface AuditLogItem {
  id: number;
  actor: string;
  action: string;
  target_type: string;
  target_id: string;
  detail_json: Record<string, unknown>;
  created_at: string;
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
  return res.json();
}

function supHeaders(token: string, supersetUrl?: string): HeadersInit {
  const h: Record<string, string> = {
    'Content-Type': 'application/json',
    'X-Superset-Token': token,
  };
  if (supersetUrl?.trim()) h['X-Superset-Url'] = supersetUrl.trim();
  return h;
}

export const governanceApi = {
  listDashboards: () => req<GovernedDashboard[]>('/api/v1/governance/dashboards'),
  getDashboardDetail: (dashboardId: number) =>
    req<GovernedDashboardDetail>(`/api/v1/governance/dashboards/${dashboardId}`),
  syncDashboards: (token: string, supersetUrl?: string) =>
    req<{ synced: number }>('/api/v1/governance/dashboards/sync', {
      method: 'POST',
      headers: supHeaders(token, supersetUrl),
      body: JSON.stringify({}),
    }),
  prepublishCheck: (dashboardId: number, token: string, supersetUrl?: string) =>
    req<PrepublishCheckReport>(`/api/v1/governance/dashboards/${dashboardId}/prepublish-check`, {
      method: 'POST',
      headers: supHeaders(token, supersetUrl),
      body: JSON.stringify({}),
    }),
  publish: (dashboardId: number, token: string, supersetUrl?: string, allowWarnings = true) =>
    req<{ version_number: number; release_id: number }>(
      `/api/v1/governance/dashboards/${dashboardId}/publish`,
      {
        method: 'POST',
        headers: supHeaders(token, supersetUrl),
        body: JSON.stringify({ allow_warnings: allowWarnings }),
      },
    ),
  offline: (dashboardId: number, token: string, supersetUrl?: string) =>
    req<{ state: string }>(`/api/v1/governance/dashboards/${dashboardId}/offline`, {
      method: 'POST',
      headers: supHeaders(token, supersetUrl),
      body: JSON.stringify({}),
    }),
  rollback: (dashboardId: number, releaseId: number, token: string, supersetUrl?: string) =>
    req<{ new_version_number: number }>(
      `/api/v1/governance/dashboards/${dashboardId}/rollback/${releaseId}`,
      {
        method: 'POST',
        headers: supHeaders(token, supersetUrl),
        body: JSON.stringify({}),
      },
    ),
  scanDrift: () =>
    req<{ checked_published_dashboards: number; drifted_count: number }>(
      '/api/v1/governance/drift/scan',
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) },
    ),
  listAuditLogs: (params: { actor?: string; action?: string; limit?: number }) => {
    const sp = new URLSearchParams();
    if (params.actor) sp.set('actor', params.actor);
    if (params.action) sp.set('action', params.action);
    if (params.limit) sp.set('limit', String(params.limit));
    return req<AuditLogItem[]>(`/api/v1/governance/audit-logs?${sp.toString()}`);
  },
};
