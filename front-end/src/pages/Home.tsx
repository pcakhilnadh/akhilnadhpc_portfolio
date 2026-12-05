import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Avatar } from "../features/avatar/Avatar";
import { FRAMING, headVars, type Layout } from "../features/avatar/framing";
import { useAvatarState } from "../features/avatar/useAvatarState";
import { Chat, type StageProps } from "../features/chat/Chat";
import { SayHiButton } from "../features/chat/SayHiButton";
import { PersonalInfo } from "../features/profile/PersonalInfo";
import { useLayout } from "../hooks/useBreakpoint";
import { useElementSize } from "../hooks/useElementSize";
import { useCoarsePointer, useReducedMotion } from "../hooks/useMediaQuery";
import "./home.css";

/**
 * Home: the inner app, everything between the Navbar and the Footer.
 * It shows one of two views in the same one-screen space:
 *
 *   intro (resting)   <Intro />: the static portrait, the "Say hi" button and
 *                     <PersonalInfo /> (name, role, bio).
 *   chat (after "Say hi", i.e. avatar.open())
 *                     <Chat />: the 3D avatar and the conversation panel.
 *
 * Closing the chat (✕ or Esc, avatar.close()) brings the intro back.
 */
export function Home() {
  const homeRef = useRef<HTMLElement>(null);
  const layout = useLayout();
  const reducedMotion = useReducedMotion();
  const coarse = useCoarsePointer();
  const { active } = useAvatarState();
  const [inView, setInView] = useState(true);

  useEffect(() => {
    const home = homeRef.current;
    if (!home) return;
    const io = new IntersectionObserver(([entry]) => setInView(entry.isIntersecting), { threshold: 0.02 });
    io.observe(home);
    return () => io.disconnect();
  }, []);

  const stage: StageProps = { eventSource: homeRef, running: inView, reducedMotion, lowPower: coarse };

  return (
    <section
      ref={homeRef}
      id="home"
      className="home"
      data-layout={layout}
      data-view={active ? "chat" : "intro"}
      aria-labelledby={active ? "chat-title" : "profile-title"}
    >
      {active ? <Chat layout={layout} stage={stage} /> : <Intro layout={layout} stage={stage} />}
    </section>
  );
}

/** The resting view: portrait (left, or top on phones) and who this is (right, or below). */
function Intro({ layout, stage }: { layout: Layout; stage: StageProps }) {
  const [stageRef, box] = useElementSize<HTMLDivElement>();
  const framing = FRAMING[layout];

  return (
    <>
      <div ref={stageRef} className="home__stage" style={headVars(framing, box) as CSSProperties}>
        <Avatar {...stage} framing={framing} />
        <SayHiButton />
      </div>

      <div className="container home__info">
        <PersonalInfo />
      </div>
    </>
  );
}
