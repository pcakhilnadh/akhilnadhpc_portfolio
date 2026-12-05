/**
 * Talks to the FastAPI back-end (back-end/app/routers/chat.py). The reply comes back as a
 * plain-text stream; each chunk is handed to `onText` as it arrives.
 *
 * Same origin in production (vercel.json routes /api to the back-end); in `npm run dev`
 * Vite proxies /api to http://localhost:8000.
 */

export interface Turn {
  role: "user" | "assistant";
  content: string;
}

export class ChatError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function streamChat(
  message: string,
  history: Turn[],
  onText: (chunk: string) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ message, history }),
    signal,
  });
  const isText = res.headers.get("content-type")?.startsWith("text/plain");
  if (!res.ok || !res.body || !isText) {
    let error = "";
    try {
      error = ((await res.json()) as { error?: string }).error ?? "";
    } catch {
      /* not JSON (e.g. the back-end isn't running) */
    }
    throw new ChatError(res.ok ? 502 : res.status, error);
  }

  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (value) onText(value);
  }
}
