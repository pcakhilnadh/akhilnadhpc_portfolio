import type { CSSProperties } from "react";
import { Avatar } from "../avatar/Avatar";
import type { Avatar3DProps } from "../avatar/Avatar3D";
import { FRAMING, headVars, type Framing, type Layout } from "../avatar/framing";
import { useElementSize, type Box } from "../../hooks/useElementSize";
import { ChatPanel } from "./ChatPanel";
import "./chat.css";

export type StageProps = Omit<Avatar3DProps, "framing">;

/** Head (hat brim) width in px when the avatar sits in the corner on phones / portrait tablets. */
const CORNER_HEAD: Record<Layout, number> = { mobile: 92, tablet: 120, wide: 0 };
/** Height of the text box row, the privacy note under it and the panel's bottom padding (see chat.css). */
const FORM_H = 48 + 26 + 14;

/**
 * Where the avatar stands in the chat. The 3D scene always fills the whole
 * screen behind the conversation, so the chat feels part of it:
 *  - wide:    exactly where the intro had it (left), so opening the chat
 *             doesn't move the avatar, only the words around it change.
 *  - stacked: shrunk into the bottom-left corner, right above the text box,
 *             so its newest line appears beside it (like a messenger avatar)
 *             while older lines float up and fade into the scene.
 */
function chatFraming(layout: Layout, box: Box): Framing {
  if (layout === "wide") return FRAMING.wide;
  const head = CORNER_HEAD[layout];
  const gutter = Math.min(40, Math.max(16, box.w * 0.04));
  const cx = gutter + head / 2;
  const cy = box.h - FORM_H - 14 - head * 0.62;
  return {
    variant: "head",
    x: (cx / box.w) * 2 - 1,
    y: 1 - (cy / box.h) * 2,
    size: head / Math.min(box.w, box.h),
    papers: 4,
  };
}

/**
 * Chat: the conversation view, shown in place of the intro once the visitor
 * says hi. It holds two layers:
 *   - <Avatar />     the 3D scene, full-bleed behind everything.
 *   - <ChatPanel />  the conversation, floating over the scene
 *                    (right column on wide screens, the whole screen on phones).
 */
export function Chat({ layout, stage }: { layout: Layout; stage: StageProps }) {
  const [sceneRef, box] = useElementSize<HTMLDivElement>();
  const framing = chatFraming(layout, box);

  return (
    <div
      className="chat"
      data-layout={layout}
      style={{ ...headVars(framing, box), "--corner-head": `${CORNER_HEAD[layout]}px` } as CSSProperties}
    >
      <div ref={sceneRef} className="chat__scene">
        <Avatar {...stage} framing={framing} />
      </div>
      <ChatPanel />
    </div>
  );
}
