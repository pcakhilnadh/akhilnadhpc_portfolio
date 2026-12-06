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

/** Tag each reply with the guard's verdict (relevant / irrelevant): in `npm run dev`, or with ?debug in the URL.
 * The full details (category, layer, reason, model, sources) stay in the response headers. */
const DEBUG = import.meta.env.DEV || new URLSearchParams(window.location.search).has("debug");

/** Starter questions; two are offered at random. The back-end answers each of them straight away
 * (back-end/app/quick.py), so the model is only needed once the visitor digs deeper. */
const SUGGESTIONS = [
  "What projects have you built?",
  "Which ML models have you used?",
  "Tell me about your experience",
  "What are your skills?",
];

function pickTwo<T>(items: T[]): T[] {
  const shuffled = [...items].sort(() => Math.random() - 0.5);
  return shuffled.slice(0, 2);
}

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
  const [suggestions] = useState(() => pickTwo(SUGGESTIONS));
  // The reply still streaming in, if any: the avatar keeps talking while it waits for more words.
  const [live, setLive] = useState<number | null>(null);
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

  // Once the 3D avatar is on screen: nod and say hello, unless the visitor has already started
  // talking while it loaded (a late greeting would land after their answers).
  const chatted = useRef(false);
  useEffect(() => {
    if (!ready) return;
    if (!chatted.current) avatar.say(site.avatarGreeting);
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

  // While a reply is on its way the avatar looks thoughtful.
  useEffect(() => {
    avatar.setThinking(busy && waiting);
    return () => avatar.setThinking(false);
  }, [busy, waiting]);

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

    chatted.current = true;
    add("visitor", question);
    setDraft("");
    setWaiting(true);
    setBusy(true);

    const controller = new AbortController();
    request.current = controller;
    const id = nextId.current++;
    setLive(id);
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
        setLive(null);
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
            {m.from === "avatar" ? <Spoken text={m.text} live={m.id === live} onGrow={stickToBottom} /> : m.text}
            {m.meta?.link && m.id !== live && (
              <a className="msg__link" href={m.meta.link.href} onClick={() => avatar.play("Nod")}>
                {m.meta.link.label} <span aria-hidden="true">↓</span>
              </a>
            )}
            {DEBUG && m.meta?.category && <ReplyTags meta={m.meta} />}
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
          {suggestions.map((s) => (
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
    </div>
  );
}

/** "nvidia/nemotron-3.5-bolt-e4b" -> "nemotron-3.5-bolt-e4b". */
const shortModel = (id: string) => id.split("/").pop() || id;

/**
 * How a reply was produced, under a hairline (dev / ?debug only): relevant or not, what
 * answered it (a quick rule-based answer, the chat model, or the guardrail), which guard
 * layer decided, and for blocked questions, why.
 */
function ReplyTags({ meta }: { meta: ReplyMeta }) {
  const blocked = meta.category !== "relevant";
  const quick = meta.reason?.startsWith("quick answer") ?? false;
  // ⚡ quick answer, 🤖 the chat model, 🛡️ the guard (what caught the question).
  const source = quick
    ? "⚡ quick answer"
    : meta.model
      ? `🤖 ${shortModel(meta.model)}${meta.fallback ? " · fallback" : ""}`
      : null;
  // What caught the question: the judge model, Laya or the regex rules (quick answers say so above).
  const catcher = meta.guardModel ?? meta.layer;
  const layer = !quick && catcher ? `🛡️ ${shortModel(catcher)}` : null;
  // Why a question was blocked; relevant replies need no explanation. "(laya unavailable)" only
  // means the Laya service isn't running (it isn't deployed on Vercel), so it's left out.
  const reason = blocked && meta.reason ? meta.reason.replace(/\s*\(laya unavailable\)\s*$/, "") || null : null;
  return (
    <span className="msg__meta" aria-hidden="true">
      <span className="msg__tags">
        <small className="msg__tag" data-strong={blocked || undefined}>
          {blocked ? "irrelevant" : "relevant"}
        </small>
        {source && <small className="msg__tag">{source}</small>}
        {layer && <small className="msg__tag">{layer}</small>}
      </span>
      {reason && <small className="msg__reason">{reason}</small>}
    </span>
  );
}

/** Per word, and the extra breath after punctuation, in ms: quicker than real speech, but with its rhythm. */
const WORD_MS = 55;
const PAUSE_MS: [RegExp, number][] = [
  [/[.!?…]["')\]]*$/, 320],
  [/[,;:—–]["')\]]*$/, 160],
];

/**
 * An avatar reply, revealed word by word as if the avatar is saying it, with
 * the mouth moving while words appear and resting at each pause. The full text
 * is in the DOM from the start for screen readers; only the visible copy is paced.
 * Streamed replies grow `text` as they arrive and the reveal follows along.
 */
function Spoken({ text, live, onGrow }: { text: string; live: boolean; onGrow: () => void }) {
  const reducedMotion = useReducedMotion();
  const words = text.split(/(\s+)/);
  const [shown, setShown] = useState(reducedMotion ? words.length : 0);
  const me = useRef(Symbol("spoken"));

  useEffect(() => {
    const who = me.current;
    if (shown >= words.length) {
      // Caught up with a reply that is still streaming: keep talking until the rest arrives.
      avatar.setTalking(who, live && !reducedMotion);
      return;
    }
    const last = words[shown - 2] ?? "";
    const pause = PAUSE_MS.find(([re]) => re.test(last))?.[1] ?? 0;
    // Mouth still during the breath after a sentence or clause, moving while words come.
    avatar.setTalking(who, pause === 0);
    const resume = pause ? window.setTimeout(() => avatar.setTalking(who, true), pause) : 0;
    const t = window.setTimeout(() => setShown((n) => n + 2), WORD_MS + pause);
    return () => {
      window.clearTimeout(t);
      window.clearTimeout(resume);
    };
  }, [shown, words.length, live]);

  useEffect(() => {
    const who = me.current;
    return () => avatar.setTalking(who, false);
  }, []);

  useEffect(onGrow, [shown]);

  const done = shown >= words.length;
  return (
    <>
      <span className="visually-hidden">{text}</span>
      <span aria-hidden="true" className="msg__spoken" data-done={done || undefined}>
        <Lines text={words.slice(0, shown).join("")} />
      </span>
    </>
  );
}

/** A list item line: "• ", "- " or "1. " at the start. */
const ITEM = /^\s*(?:[•\-*]|\d+\.)\s+/;

/**
 * Replies are plain text; each line is shown on its own, and list lines ("• " / "1. ")
 * get a hanging indent so wrapped items stay aligned. "- " and "* " are shown as "•".
 */
function Lines({ text }: { text: string }) {
  return (
    <>
      {text
        .split("\n")
        .map((line) => line.trimEnd())
        .filter((line, i, all) => line || (i > 0 && i < all.length - 1 && all[i - 1] !== ""))
        .map((line, i) => {
          const mark = line.match(ITEM)?.[0].trim();
          if (!mark) return <span key={i} className="msg__line">{line}</span>;
          return (
            <span key={i} className="msg__line msg__item">
              <span className="msg__mark">{/^\d/.test(mark) ? mark : "•"}</span>
              {line.replace(ITEM, "")}
            </span>
          );
        })}
    </>
  );
}
