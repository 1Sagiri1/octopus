export interface AuthUser {
  username: string;
  email: string;
  roles: string[];
  role_tier: 'super_admin' | 'bi_admin' | 'viewer';
  is_super_admin: boolean;
  is_bi_admin: boolean;
}

export interface LoginResponse {
  access_token: string;
  refresh_token: string | null;
  superset_url: string;
  user: AuthUser;
}

export interface PortalDashboardItem {
  superset_dashboard_id: number;
  title: string;
  domains: string[];
  is_favorite: boolean;
  view_url: string;
  standalone_url: string;
  updated_at: string | null;
}

const TOKEN_KEY = 'octopus_superset_jwt';
const URL_KEY = 'octopus_superset_url';

export function getSavedAuthToken(): string {
  return sessionStorage.getItem(TOKEN_KEY) || '';
}

export function getSavedSupersetUrl(): string {
  return sessionStorage.getItem(URL_KEY) || 'http://localhost:8088';
}

export function saveAuthSession(token: string, supersetUrl: string): void {
  sessionStorage.setItem(TOKEN_KEY, token);
  sessionStorage.setItem(URL_KEY, supersetUrl);
}

export function clearAuthSession(): void {
  sessionStorage.removeItem(TOKEN_KEY);
}

export function buildAuthHeaders(extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = { ...(extra || {}) };
  const token = getSavedAuthToken();
  const supUrl = getSavedSupersetUrl();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
    headers['X-Superset-Token'] = token;
  }
  if (supUrl) {
    headers['X-Superset-Url'] = supUrl;
  }
  return headers;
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

export const authApi = {
  login: (payload: { username: string; password: string; superset_url?: string }) =>
    req<LoginResponse>('/api/v1/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  me: () => req<AuthUser & { auth_enabled: boolean }>('/api/v1/auth/me'),
};

export const portalApi = {
  listDashboards: (params?: { q?: string; domain?: string; favorites_only?: boolean }) => {
    const sp = new URLSearchParams();
    if (params?.q) sp.set('q', params.q);
    if (params?.domain) sp.set('domain', params.domain);
    if (params?.favorites_only) sp.set('favorites_only', 'true');
    return req<{ username: string; role_tier: string; dashboards: PortalDashboardItem[] }>(
      `/api/v1/portal/dashboards?${sp.toString()}`,
    );
  },
  addFavorite: (dashboardId: number) =>
    req(`/api/v1/portal/favorites/${dashboardId}`, { method: 'POST' }),
  removeFavorite: (dashboardId: number) =>
    req(`/api/v1/portal/favorites/${dashboardId}`, { method: 'DELETE' }),
};

export const gitSyncApi = {
  saveConfig: (
    projectId: number,
    payload: { repo_url: string; branch: string; subdir?: string; token?: string },
  ) =>
    req(`/api/v1/dbt/projects/${projectId}/git-config`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  syncNow: (
    projectId: number,
    payload?: { repo_url?: string; branch?: string; subdir?: string; token?: string },
  ) =>
    req(`/api/v1/dbt/projects/${projectId}/sync/git`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    }),
};
