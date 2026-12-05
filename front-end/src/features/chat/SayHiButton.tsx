import { useEffect, useRef } from "react";
import { track } from "../../lib/analytics";
import { avatar } from "../avatar/controller";
import { preloadStage } from "../avatar/stageLoader";
import { useAvatarState } from "../avatar/useAvatarState";
import "./sayHi.css";

/** Set when the chat closes, so the button takes focus back as it reappears. */
let focusOnMount = false;
export function returnFocusToSayHi() {
  focusOnMount = true;
}

/**
 * The "Say hi to my avatar" button on the intro screen. Clicking it opens the
 * chat (avatar.open()); Home then swaps the portrait and name for <Chat />.
 * Hover / focus warms the 3D chunk so the avatar loads faster.
 */
export function SayHiButton() {
  const { supported } = useAvatarState();
  const btn = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!focusOnMount) return;
    focusOnMount = false;
    btn.current?.focus({ preventScroll: true });
  }, []);

  // No WebGL, or the 3D stage crashed: the static portrait stays and there is nothing to open.
  if (!supported) return null;

  return (
    <div className="chat-dock">
      <div className="container">
        <button
          ref={btn}
          type="button"
          className="np np-btn np-btn--ghost np-btn--sm chat-btn"
          onClick={() => {
            track("chat");
            avatar.open();
          }}
          onPointerEnter={preloadStage}
          onFocus={preloadStage}
        >
          <span>
            Say hi<span className="chat-btn__long"> to my avatar</span>
          </span>
        </button>
      </div>
    </div>
  );
}
