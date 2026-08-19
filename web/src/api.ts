import type {
  AdminToken,
  AdminUser,
  AdminUserData,
  ApiErrorPayload,
  AuthResponse,
  DashboardState,
  MeResponse,
  User,
  UserProfileUpdate,
} from "./types";

type Envelope<T> = { ok: boolean; data: T; error?: ApiErrorPayload };

const TOKEN_STORAGE_KEY = "syu_electives_token";

export class DashboardApiError extends Error {
  code: string;
  imageDataUrl?: string;
  context?: string;
  challengeId?: string;
  accountId?: number;

  constructor(payload: ApiErrorPayload) {
    super(payload.message);
    this.name = "DashboardApiError";
    this.code = payload.code;
    this.imageDataUrl = payload.image_data_url;
    this.context = payload.context;
    this.challengeId = payload.challenge_id;
    this.accountId = payload.account_id;
  }
}

// Token helpers -----------------------------------------------------------

export function getStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // ignore
  }
}

export function clearStoredToken(): void {
  setStoredToken(null);
}

// Core fetch wrapper ------------------------------------------------------

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  if (init.method && init.method !== "GET") headers.set("X-SYU-Client", "dashboard");
  const token = getStoredToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(path, { ...init, headers });
  let payload: Envelope<T>;
  try {
    payload = (await response.json()) as Envelope<T>;
  } catch {
    throw new DashboardApiError({ code: "invalid_response", message: "本地服务返回了异常响应" });
  }
  if (!response.ok || !payload.ok) {
    if (response.status === 401) clearStoredToken();
    throw new DashboardApiError(payload.error ?? { code: "request_failed", message: "请求失败" });
  }
  return payload.data;
}

export const getState = (accountId?: number | null) =>
  api<DashboardState>(accountId ? `/api/state?account_id=${accountId}` : "/api/state");

export const putJson = <T>(path: string, value: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(value) });

export const postJson = <T>(path: string, value?: unknown) =>
  api<T>(path, {
    method: "POST",
    body: value === undefined ? undefined : JSON.stringify(value),
  });

// Auth API ---------------------------------------------------------------

export type RegisterInput = {
  username: string;
  password: string;
  token: string;
  email?: string;
  nickname?: string;
};

export type LoginInput = {
  username: string;
  password: string;
};

export const register = (input: RegisterInput) =>
  postJson<AuthResponse>("/api/auth/register", input);

export const login = (input: LoginInput) =>
  postJson<AuthResponse>("/api/auth/login", input);

export const me = () => api<MeResponse>("/api/auth/me");

export const updateProfile = (input: Partial<Pick<User, "nickname" | "email">> & { password?: string }) =>
  putJson<{ user: User }>("/api/auth/profile", input as UserProfileUpdate);

export function logout(): void {
  clearStoredToken();
}

// Admin API ----------------------------------------------------------------

export const adminListTokens = () => api<AdminToken[]>("/api/admin/tokens");

export const adminCreateToken = (uses: number, note: string) =>
  postJson<AdminToken>("/api/admin/tokens", { uses, note });

export const adminDeleteToken = (tokenId: number) =>
  api<{ deleted: boolean }>(`/api/admin/tokens/${tokenId}`, { method: "DELETE" });

export const adminListUsers = () => api<AdminUser[]>("/api/admin/users");

export const adminUpdateUser = (
  userId: number,
  patch: { uses_left?: number; is_admin?: boolean },
) =>
  api<User>(`/api/admin/users/${userId}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });

export const adminGetUserData = (userId: number) =>
  api<AdminUserData>(`/api/admin/users/${userId}/data`);
