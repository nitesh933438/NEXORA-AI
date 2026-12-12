/**
 * Phase 9.1A — Authenticated In-Memory API Client for NEXORA AI.
 *
 * Security boundaries:
 * - Stores signed bearer/CSRF session credentials strictly in JavaScript memory
 *   (never persisted in localStorage or sessionStorage).
 * - Bootstraps local sessions automatically via POST /auth/bootstrap with the
 *   explicit X-Nexora-Bootstrap handshake header.
 * - Attaches Authorization: Bearer <token> and X-Nexora-CSRF on API calls.
 * - Transparently re-bootstraps and retries once on HTTP 401 token expiration/revocation.
 */

export interface AuthSessionState {
  token: string;
  tokenId: string;
  csrfToken: string;
  scopes: string[];
  expiresAt: number;
  bootstrappedAt: number;
}

export const DEFAULT_FRONTEND_SCOPES = [
  "read_only",
  "app_operations",
  "sensitive_device_ops",
] as const;

const sessionStore = new Map<string, AuthSessionState>();
const inflightBootstrap = new Map<string, Promise<AuthSessionState>>();

function normalizeBaseApi(baseApi: string): string {
  return (baseApi || "").trim().replace(/\/+$/, "");
}

function buildTargetUrl(baseApi: string, path: string): string {
  const cleanBase = normalizeBaseApi(baseApi);
  const cleanPath = path.startsWith("/") ? path : `/${path}`;
  return `${cleanBase}${cleanPath}`;
}

function createAbortError(): Error {
  const error = new Error("The operation was aborted.");
  error.name = "AbortError";
  return error;
}

/**
 * Let an individual request stop waiting for a shared auth bootstrap without
 * cancelling that bootstrap for other requests using the same API origin.
 */
function waitForRequest<T>(promise: Promise<T>, signal?: AbortSignal | null): Promise<T> {
  if (!signal) return promise;
  if (signal.aborted) return Promise.reject(createAbortError());

  return new Promise<T>((resolve, reject) => {
    let settled = false;
    const finish = (callback: (value: any) => void, value: any) => {
      if (settled) return;
      settled = true;
      signal.removeEventListener("abort", onAbort);
      callback(value);
    };
    const onAbort = () => finish(reject, createAbortError());
    signal.addEventListener("abort", onAbort, { once: true });
    promise.then(
      value => finish(resolve, value),
      error => finish(reject, error)
    );
    // Close the small race between the initial check and listener registration.
    if (signal.aborted) onAbort();
  });
}

export function clearAuthSession(baseApi?: string): void {
  if (typeof baseApi === "string") {
    const key = normalizeBaseApi(baseApi);
    sessionStore.delete(key);
    inflightBootstrap.delete(key);
    return;
  }
  sessionStore.clear();
  inflightBootstrap.clear();
}

export function getAuthSessionState(baseApi: string): AuthSessionState | null {
  const existing = sessionStore.get(normalizeBaseApi(baseApi));
  if (!existing) return null;
  if (existing.expiresAt && existing.expiresAt <= Math.floor(Date.now() / 1000) + 15) {
    sessionStore.delete(normalizeBaseApi(baseApi));
    return null;
  }
  return existing;
}

export async function bootstrapAuth(
  baseApi: string,
  forceRefresh = false
): Promise<AuthSessionState> {
  const key = normalizeBaseApi(baseApi);
  if (!forceRefresh) {
    const cached = getAuthSessionState(key);
    if (cached) return cached;
    const inflight = inflightBootstrap.get(key);
    if (inflight) return inflight;
  } else {
    sessionStore.delete(key);
  }

  const runBootstrap = async (): Promise<AuthSessionState> => {
    const resp = await fetch(buildTargetUrl(key, "/auth/bootstrap"), {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Nexora-Bootstrap": "local-client",
      },
      body: JSON.stringify({
        client_label: "nexora-web-ui",
        scopes: [...DEFAULT_FRONTEND_SCOPES],
      }),
    });

    if (!resp.ok) {
      let detail = `Authentication bootstrap failed (${resp.status})`;
      try {
        const errData = await resp.json();
        if (errData?.detail) detail = String(errData.detail);
      } catch {
        // ignore JSON parse failure
      }
      throw new Error(detail);
    }

    const data = await resp.json();
    const token = String(data?.token || "").trim();
    if (!token) {
      throw new Error("Authentication bootstrap response did not include a session token.");
    }

    const session: AuthSessionState = {
      token,
      tokenId: String(data?.token_id || ""),
      csrfToken: String(data?.csrf_token || ""),
      scopes: Array.isArray(data?.scopes) ? data.scopes.map(String) : [],
      expiresAt: typeof data?.expires_at === "number" ? data.expires_at : 0,
      bootstrappedAt: Date.now(),
    };
    sessionStore.set(key, session);
    return session;
  };

  const promise = runBootstrap().finally(() => {
    inflightBootstrap.delete(key);
  });
  inflightBootstrap.set(key, promise);
  return promise;
}

export async function apiFetch(
  baseApi: string,
  path: string,
  init: RequestInit = {}
): Promise<Response> {
  const key = normalizeBaseApi(baseApi);
  const url = buildTargetUrl(key, path);
  const cleanPath = path.startsWith("/") ? path : `/${path}`;

  // Public health endpoint does not require bootstrapping before probing backend availability
  if (cleanPath === "/health") {
    return fetch(url, init);
  }

  const performWithSession = async (session: AuthSessionState): Promise<Response> => {
    const headers = new Headers(init.headers || {});
    if (!headers.has("Authorization")) {
      headers.set("Authorization", `Bearer ${session.token}`);
    }
    if (!headers.has("X-Nexora-Token")) {
      headers.set("X-Nexora-Token", session.token);
    }
    if (session.csrfToken && !headers.has("X-Nexora-CSRF")) {
      headers.set("X-Nexora-CSRF", session.csrfToken);
    }
    return fetch(url, {
      ...init,
      headers,
    });
  };

  if (init.signal?.aborted) throw createAbortError();
  let session = await waitForRequest(bootstrapAuth(key, false), init.signal);
  if (init.signal?.aborted) throw createAbortError();
  let response = await performWithSession(session);

  if (response.status === 401 && !init.signal?.aborted) {
    clearAuthSession(key);
    session = await waitForRequest(bootstrapAuth(key, true), init.signal);
    if (init.signal?.aborted) throw createAbortError();
    response = await performWithSession(session);
  }

  return response;
}
