import { useSyncExternalStore } from "react";
import { API_ROOT } from "../../config/api";

/**
 * The visitor's sign-in session (Google), backed by /api/v1/auth/* (back-end/app/auth.py).
 *
 * The access token lives only in memory; a page load restores the session from the httpOnly
 * refresh cookie. Until the back-end has a GOOGLE_CLIENT_ID, sign-in is off and everyone is
 * signed out, so case studies stay locked.
 */

export interface SessionUser {
  email: string;
  name: string | null;
  picture: string | null;
  /** May read case-study details. */
  authorised: boolean;
}

export interface SessionState {
  /** "loading" until the first check is done. */
  status: "loading" | "signed-out" | "signed-in";
  user: SessionUser | null;
  /** Google OAuth client id, or null while sign-in isn't switched on. */
  googleClientId: string | null;
}

let state: SessionState = { status: "loading", user: null, googleClientId: null };
let accessToken: string | null = null;
const listeners = new Set<() => void>();

function set(patch: Partial<SessionState>) {
  state = { ...state, ...patch };
  listeners.forEach((l) => l());
}

interface TokenResponse {
  access_token: string;
  user: SessionUser;
}

function signedIn(body: TokenResponse) {
  accessToken = body.access_token;
  set({ status: "signed-in", user: body.user });
}

function signedOut() {
  accessToken = null;
  set({ status: "signed-out", user: null });
}

async function refresh(): Promise<boolean> {
  try {
    const res = await fetch(`${API_ROOT}/auth/refresh`, { method: "POST", credentials: "same-origin" });
    if (!res.ok) return false;
    signedIn((await res.json()) as TokenResponse);
    return true;
  } catch {
    return false;
  }
}

let started: Promise<void> | null = null;

/** Read the sign-in config and restore an existing session (once per page). */
export function startSession(): Promise<void> {
  started ??= (async () => {
    try {
      const res = await fetch(`${API_ROOT}/auth/config`);
      const config = res.ok ? ((await res.json()) as { google_client_id: string | null }) : null;
      set({ googleClientId: config?.google_client_id ?? null });
      if (config?.google_client_id && (await refresh())) return;
    } catch {
      /* back-end unreachable: stay signed out */
    }
    signedOut();
  })();
  return started;
}

/** Exchange a Google ID token for a session. Throws with a readable message on failure. */
export async function signIn(googleCredential: string): Promise<SessionUser> {
  const res = await fetch(`${API_ROOT}/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify({ credential: googleCredential }),
  });
  if (!res.ok) {
    const detail = ((await res.json().catch(() => ({}))) as { detail?: string }).detail;
    throw new Error(detail || "Sign-in failed. Please try again.");
  }
  const body = (await res.json()) as TokenResponse;
  signedIn(body);
  return body.user;
}

export async function signOut(): Promise<void> {
  await fetch(`${API_ROOT}/auth/logout`, { method: "POST", credentials: "same-origin" }).catch(() => undefined);
  signedOut();
}

/** fetch() with the access token; on 401 it refreshes once and retries. */
export async function authFetch(url: string, init: RequestInit = {}): Promise<Response> {
  const go = () =>
    fetch(url, { ...init, headers: { ...init.headers, ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}) } });
  const res = await go();
  if (res.status !== 401 || !(await refresh())) {
    if (res.status === 401) signedOut();
    return res;
  }
  return go();
}

/** Live session state; starts the session check on first use. */
export function useSession(): SessionState {
  void startSession();
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => state,
    () => state,
  );
}

/* ---------------------------------------------------------------- login popup */

type LoginRequest = { reason: string; then?: () => void };
const loginListeners = new Set<(r: LoginRequest | null) => void>();

/** Ask the visitor to sign in (opens the login popup); `then` runs once they're authorised. */
export function requestLogin(reason: string, then?: () => void) {
  loginListeners.forEach((l) => l({ reason, then }));
}

export function onLoginRequest(listener: (r: LoginRequest | null) => void) {
  loginListeners.add(listener);
  return () => {
    loginListeners.delete(listener);
  };
}
