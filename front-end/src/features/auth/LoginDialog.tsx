import { useEffect, useRef, useState } from "react";
import { onLoginRequest, signIn, signOut, useSession } from "./session";
import "./login.css";

const GSI_SRC = "https://accounts.google.com/gsi/client";

interface GoogleId {
  initialize(options: { client_id: string; callback: (r: { credential: string }) => void }): void;
  renderButton(el: HTMLElement, options: Record<string, string | number>): void;
}
declare global {
  interface Window {
    google?: { accounts: { id: GoogleId } };
  }
}

function loadGoogle(): Promise<GoogleId> {
  return new Promise((resolve, reject) => {
    if (window.google) return resolve(window.google.accounts.id);
    const script = document.createElement("script");
    script.src = GSI_SRC;
    script.async = true;
    script.onload = () => (window.google ? resolve(window.google.accounts.id) : reject(new Error("Google Sign-In didn't load")));
    script.onerror = () => reject(new Error("Couldn't load Google Sign-In"));
    document.head.appendChild(script);
  });
}

/**
 * The login popup, opened with requestLogin() (e.g. from a locked "Case study" button).
 * With sign-in switched off (no GOOGLE_CLIENT_ID on the back-end) the Google button is
 * shown disabled, so nobody can get in yet.
 */
export function LoginDialog() {
  const ref = useRef<HTMLDialogElement>(null);
  const buttonSlot = useRef<HTMLDivElement>(null);
  const session = useSession();
  const [request, setRequest] = useState<{ reason: string; then?: () => void } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(
    () =>
      onLoginRequest((r) => {
        setError(null);
        setRequest(r);
      }),
    [],
  );

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (request && !d.open) d.showModal();
    if (!request && d.open) d.close();
  }, [request]);

  // Signed in and allowed: carry on with what the visitor was doing.
  useEffect(() => {
    if (request && session.user?.authorised) {
      const then = request.then;
      setRequest(null);
      then?.();
    }
  }, [request, session.user]);

  // The real Google button, once sign-in is switched on.
  const clientId = session.googleClientId;
  useEffect(() => {
    if (!request || !clientId || session.user || !buttonSlot.current) return;
    let cancelled = false;
    loadGoogle()
      .then((google) => {
        if (cancelled || !buttonSlot.current) return;
        google.initialize({
          client_id: clientId,
          callback: ({ credential }) => {
            setBusy(true);
            setError(null);
            signIn(credential)
              .catch((e: unknown) => setError(e instanceof Error ? e.message : "Sign-in failed"))
              .finally(() => setBusy(false));
          },
        });
        google.renderButton(buttonSlot.current, { theme: "outline", size: "large", shape: "rectangular", width: 260 });
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Couldn't load Google Sign-In"));
    return () => {
      cancelled = true;
    };
  }, [request, clientId, session.user]);

  const close = () => setRequest(null);
  const notAllowed = session.status === "signed-in" && !session.user?.authorised;

  return (
    <dialog
      ref={ref}
      className="login"
      aria-labelledby="login-title"
      onClose={close}
      onClick={(e) => e.target === ref.current && close()}
    >
      {request && (
        <div className="login__panel np">
          <button type="button" className="np np-btn np-btn--ghost np-btn--sm login__close" onClick={close} aria-label="Close">
            ✕
          </button>
          <p className="login__lock" aria-hidden="true">
            🔒
          </p>
          <h3 id="login-title" className="login__title">
            {notAllowed ? "No access yet" : "Sign in to read case studies"}
          </h3>
          <p className="login__reason">
            {notAllowed
              ? `You're signed in as ${session.user?.email}, but case studies are shared with invited visitors only.`
              : request.reason}
          </p>

          {notAllowed ? (
            <button type="button" className="np np-btn np-btn--ghost np-btn--sm" onClick={() => void signOut()}>
              Use another account
            </button>
          ) : clientId ? (
            <div className="login__google" aria-busy={busy || undefined}>
              <div ref={buttonSlot} />
            </div>
          ) : (
            <>
              <button type="button" className="np np-btn np-btn--primary login__disabled" disabled>
                <span aria-hidden="true">G</span> Continue with Google
              </button>
              <p className="login__note">Sign-in opens soon.</p>
            </>
          )}
          {error && (
            <p className="login__error" role="alert">
              {error}
            </p>
          )}
        </div>
      )}
    </dialog>
  );
}
