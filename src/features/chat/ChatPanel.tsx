import { useEffect, useRef, useState, type FormEvent } from "react";
import { useReducedMotion } from "../../hooks/useMediaQuery";
import { site } from "../../config/site";
import { avatar } from "../avatar/controller";
import { useAvatarState } from "../avatar/useAvatarState";
import { returnFocusToSayHi } from "./SayHiButton";

interface Message {
  id: number;
  from: "avatar" | "visitor";
  text: string;
}

const SUGGESTIONS = ["What projects have you built?", "Which ML tools do you use?", "Tell me about your experience"];

/** Stand-in reply until the RAG endpoint (api/chat) exists. */
const PLACEHOLDER_REPLY =
  "I'm still learning to answer that. Soon I'll reply from my projects, skills and experience. For now, scroll down to explore them.";

/**
 * ChatPanel: the conversation. Messages from the avatar arrive as `say`
 * events on the avatar controller, so whatever produces replies later (the
 * RAG backend, then TTS + lip-sync) only has to call `avatar.say(text)`.
 */
export function ChatPanel() {
  const { ready } = useAvatarState();
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [waiting, setWaiting] = useState(true);
  const nextId = useRef(0);
  const logRef = useRef<HTMLOListElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const replyTimer = useRef<number | undefined>(undefined);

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
      window.clearTimeout(replyTimer.current);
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

  function send(text: string) {
    const question = text.trim();
    if (!question) return;
    add("visitor", question);
    setDraft("");
    setWaiting(true);
    window.clearTimeout(replyTimer.current);
    replyTimer.current = window.setTimeout(() => {
      avatar.say(PLACEHOLDER_REPLY);
      avatar.play("Nod");
    }, 700);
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
        <button type="submit" className="np np-btn np-btn--primary np-btn--sm chat-panel__send" disabled={!draft.trim()}>
          Send
        </button>
        <button type="button" className="chat-panel__close" aria-label="Close chat" title="Close chat (Esc)" onClick={close}>
          <span aria-hidden="true">×</span>
        </button>
      </form>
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
