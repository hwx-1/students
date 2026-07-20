import type { ApiErrorPayload, DashboardState } from "./types";

type Envelope<T> = { ok: boolean; data: T; error?: ApiErrorPayload };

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

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  if (init.method && init.method !== "GET") headers.set("X-SYU-Client", "dashboard");
  const response = await fetch(path, { ...init, headers });
  let payload: Envelope<T>;
  try {
    payload = (await response.json()) as Envelope<T>;
  } catch {
    throw new DashboardApiError({ code: "invalid_response", message: "本地服务返回了异常响应" });
  }
  if (!response.ok || !payload.ok) {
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
