import { useEffect, useRef, useState, type FormEvent } from "react";
import { useReducedMotion } from "../../hooks/useMediaQuery";
import { site } from "../../config/site";
import { avatar } from "../avatar/controller";
import { useAvatarState } from "../avatar/useAvatarState";
import { returnFocusToSayHi } from "./SayHiButton";
import { ChatError, streamChat, visitorId, type ReplyMeta, type Turn } from "./api";

interface Message {
  id: number;
  from: "avatar" | "visitor";
  text: string;
  meta?: ReplyMeta;
}

/** Show how each reply was decided (guard verdict + model) under the bubble: in `npm run dev`, or with ?debug in the URL. */
const DEBUG = import.meta.env.DEV || new URLSearchParams(window.location.search).has("debug");

function metaLabel(meta: ReplyMeta): string {
  const verdict = meta.category === "relevant" ? "relevant" : `blocked: ${meta.category}`;
  const reason = meta.reason ? ` (${meta.reason})` : "";
  const model = meta.model ? ` → ${meta.fallback ? "fallback model" : "model"}: ${meta.model}` : " → guard reply";
  const context = meta.model ? ` · context: ${meta.sources.length ? meta.sources.join(", ") : "none"}` : "";
  return `guard: ${verdict} via ${meta.layer}${reason}${model}${context}`;
}

const SUGGESTIONS = ["What projects have you built?", "Which ML tools do you use?", "Tell me about your experience"];

const TOO_MANY = "You're asking faster than I can think. Give me a minute and ask again.";
const OFFLINE = "I can't reach my brain right now. Try again in a little while.";

/**
 * ChatPanel: the conversation. The greeting arrives as a `say` event on the
 * avatar controller; replies to questions stream in from the back-end
 * (POST /api/chat, see ./api.ts) and grow in place as the text arrives.
 */
export function ChatPanel() {
  const { ready } = useAvatarState();
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [waiting, setWaiting] = useState(true);
  const nextId = useRef(0);
  const logRef = useRef<HTMLOListElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  // One id per opened chat, plus this browser's id, so the back-end can keep the conversation together.
  const ids = useRef({ sessionId: crypto.randomUUID(), visitorId: visitorId() });

  const add = (from: Message["from"], text: string) =>
    setMessages((list) => [...list, { id: nextId.current++, from, text }]);

  // The avatar's words land in the log.
  useEffect(
    () =>
      avatar.subscribe((event) => {
        if (event.type !== "say") return;
        add("avatar", event.text);
        setWaiting(false);
      }),
    [],
  );

  // Once the 3D avatar is on screen: nod and say hello.
  useEffect(() => {
    if (!ready) return;
    avatar.say(site.avatarGreeting);
    avatar.play("Nod");
  }, [ready]);

  // Focus the text box on open; Esc closes the chat.
  useEffect(() => {
    inputRef.current?.focus({ preventScroll: true });
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      request.current?.abort();
    };
  }, []);

  // Keep the newest message in view (also while a reply is still being "spoken").
  const stickToBottom = () => {
    const log = logRef.current;
    if (log) log.scrollTop = log.scrollHeight;
  };
  useEffect(stickToBottom, [messages, waiting]);

  function close() {
    returnFocusToSayHi();
    avatar.close();
  }

  async function send(text: string) {
    const question = text.trim();
    if (!question || busy) return;
    // The last few turns, so follow-up questions make sense.
    const history: Turn[] = messages
      .filter((m) => m.text)
      .slice(-6)
      .map((m) => ({ role: m.from === "avatar" ? "assistant" : "user", content: m.text }));

    add("visitor", question);
    setDraft("");
    setWaiting(true);
    setBusy(true);

    const controller = new AbortController();
    request.current = controller;
    const id = nextId.current++;
    let started = false;
    let meta: ReplyMeta | undefined;
    const grow = (chunk: string) => {
      if (!started) {
        started = true;
        setWaiting(false);
        setMessages((list) => [...list, { id, from: "avatar", text: chunk, meta }]);
        avatar.play("Nod");
      } else {
        setMessages((list) => list.map((m) => (m.id === id ? { ...m, text: m.text + chunk } : m)));
      }
    };

    try {
      await streamChat(question, history, grow, controller.signal, (m) => (meta = m), ids.current);
      if (!started) grow("Hmm, I lost my words there. Ask me again?");
    } catch (err) {
      if (controller.signal.aborted) return;
      grow(started ? " …" : err instanceof ChatError && err.status === 429 ? TOO_MANY : OFFLINE);
      avatar.play("Shake");
    } finally {
      if (!controller.signal.aborted) {
        setWaiting(false);
        setBusy(false);
      }
    }
  }

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    send(draft);
  };

  const askedAnything = messages.some((m) => m.from === "visitor");
  // The line the avatar is "saying" right now; earlier lines step back a little.
  const lastAvatar = [...messages].reverse().find((m) => m.from === "avatar");
  const speaking = waiting || !lastAvatar ? -1 : lastAvatar.id;

  return (
    <div className="chat-panel">
      <h2 id="chat-title" className="visually-hidden">
        Chat with {site.firstName}'s avatar
      </h2>

      <ol ref={logRef} className="chat-panel__log" aria-live="polite" aria-label="Conversation">
        {messages.map((m) => (
          <li key={m.id} className={`msg msg--${m.from}`} data-current={m.id === speaking || undefined}>
            <span className="visually-hidden">{m.from === "avatar" ? `${site.firstName}'s avatar: ` : "You: "}</span>
            {m.from === "avatar" ? <Spoken text={m.text} onGrow={stickToBottom} /> : m.text}
            {DEBUG && m.meta?.category && (
              <small className="msg__meta" data-blocked={m.meta.category !== "relevant" || undefined} aria-hidden="true">
                {metaLabel(m.meta)}
              </small>
            )}
          </li>
        ))}
        {waiting && (
          <li className="msg msg--avatar msg--typing" aria-label="Typing">
            <span />
            <span />
            <span />
          </li>
        )}
      </ol>

      {/* offered once the avatar has said hello, so a question never lands before the greeting */}
      {ready && !waiting && !askedAnything && (
        <div className="chat-panel__suggest" aria-label="Suggested questions">
          {SUGGESTIONS.map((s) => (
            <button key={s} type="button" className="chat-chip" onClick={() => send(s)}>
              {s}
            </button>
          ))}
        </div>
      )}

      <form className="chat-panel__form" onSubmit={onSubmit}>
        <label htmlFor="chat-input" className="visually-hidden">
          Message {site.firstName}'s avatar
        </label>
        <input
          ref={inputRef}
          id="chat-input"
          className="chat-panel__input"
          type="text"
          autoComplete="off"
          enterKeyHint="send"
          maxLength={500}
          placeholder="Ask about my projects, skills, experience…"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
        />
        <button type="submit" className="np np-btn np-btn--primary np-btn--sm chat-panel__send" disabled={!draft.trim() || busy}>
          Send
        </button>
        <button type="button" className="chat-panel__close" aria-label="Close chat" title="Close chat (Esc)" onClick={close}>
          <span aria-hidden="true">×</span>
        </button>
      </form>
      <p className="chat-panel__note">Conversations are saved to improve the avatar. Please don't share personal details.</p>
    </div>
  );
}

/**
 * An avatar reply, revealed word by word as if the avatar is saying it. The
 * full text is in the DOM from the start for screen readers; only the visible
 * copy is paced. Later, streamed tokens from the backend can feed this directly.
 */
function Spoken({ text, onGrow }: { text: string; onGrow: () => void }) {
  const reducedMotion = useReducedMotion();
  const words = text.split(/(\s+)/);
  const [shown, setShown] = useState(reducedMotion ? words.length : 0);

  useEffect(() => {
    if (shown >= words.length) return;
    const t = window.setTimeout(() => setShown((n) => n + 2), 45);
    return () => window.clearTimeout(t);
  }, [shown, words.length]);

  useEffect(onGrow, [shown]);

  const done = shown >= words.length;
  return (
    <>
      <span className="visually-hidden">{text}</span>
      <span aria-hidden="true" className="msg__spoken" data-done={done || undefined}>
        {words.slice(0, shown).join("")}
      </span>
    </>
  );
}
