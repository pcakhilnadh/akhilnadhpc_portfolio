import { API_ROOT } from "../../config/api";

/**
 * Talks to the FastAPI back-end (POST /api/v1/chat, back-end/app/routers/chat.py). The reply
 * comes back as a plain-text stream; each chunk is handed to `onText` as it arrives.
 */

export interface Turn {
  role: "user" | "assistant";
  content: string;
}

/** How the back-end handled a question (from the reply's headers), for the debug badge. */
export interface ReplyMeta {
  /** relevant | off_topic | secrets | injection | personal */
  category: string | null;
  /** rules | judge | fallback */
  layer: string | null;
  reason: string | null;
  /** Who decided: the judge's model id, or the layer ("rules", "laya", "fallback"). */
  guardModel: string | null;
  /** Which chat model answered; null when the guard answered instead. */
  model: string | null;
  /** True when the main chat model failed and the fallback model answered. */
  fallback: boolean;
  /** Portfolio chunks the answer was based on (RAG), e.g. ["projects/mytracker", ...]. */
  sources: string[];
  /** A section of the page with the full story (quick answers), shown as a link under the reply. */
  link: { href: string; label: string } | null;
}

/** Which conversation and which browser a message belongs to (stored with the chat log). */
export interface ChatIds {
  sessionId: string;
  visitorId: string | null;
}

const VISITOR_KEY = "chat-visitor-id";

/** A random id for this browser, kept so its conversations can be grouped. Null if storage is blocked. */
export function visitorId(): string | null {
  try {
    let id = localStorage.getItem(VISITOR_KEY);
    if (!id) {
      id = crypto.randomUUID();
      localStorage.setItem(VISITOR_KEY, id);
    }
    return id;
  } catch {
    return null;
  }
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
  onMeta?: (meta: ReplyMeta) => void,
  ids?: ChatIds,
): Promise<void> {
  const res = await fetch(`${API_ROOT}/chat`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ message, history, session_id: ids?.sessionId, visitor_id: ids?.visitorId ?? undefined }),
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

  onMeta?.({
    category: res.headers.get("x-guard-category"),
    layer: res.headers.get("x-guard-layer"),
    reason: res.headers.get("x-guard-reason"),
    model: res.headers.get("x-llm-model"),
    guardModel: res.headers.get("x-guard-model"),
    fallback: res.headers.get("x-llm-fallback") === "1",
    sources: (res.headers.get("x-rag-sources") ?? "").split(",").filter(Boolean),
    link: sectionLink(res.headers.get("x-reply-link"), res.headers.get("x-reply-link-label")),
  });

  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (value) onText(value);
  }
}

/** Only in-page anchors ("#projects"), never an arbitrary URL from a header. */
function sectionLink(href: string | null, label: string | null): ReplyMeta["link"] {
  return href && /^#[a-z][a-z0-9-]*$/.test(href) ? { href, label: label || "Read more" } : null;
}
