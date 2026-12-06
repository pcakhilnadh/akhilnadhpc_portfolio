import { useEffect, useMemo, useRef } from "react";
import { useFrame, useLoader, type ThreeEvent } from "@react-three/fiber";
import {
  AnimationMixer,
  Box3,
  type Group,
  LoopOnce,
  type Mesh,
  type Object3D,
  Vector3,
  type AnimationAction,
} from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { MeshoptDecoder } from "three/examples/jsm/libs/meshopt_decoder.module.js";
import { avatar, type AvatarClip } from "../controller";
import { MODEL_URL } from "../model";
import { RollNeck } from "./RollNeck";
import { addMouth } from "./mouth";
import { monochromize } from "./monochrome";
import { clamp, damp, fromControl, stage } from "./stageState";

const configureLoader = (loader: GLTFLoader) => {
  loader.setMeshoptDecoder(MeshoptDecoder);
};

/** Where the eyes wander while thinking (look x, y; up is positive): up and to either side. */
const THINK_SPOTS: [number, number][] = [
  [-0.55, 0.6],
  [0.45, 0.55],
  [-0.2, 0.75],
  [0.15, 0.4],
];

interface DragState {
  id: number;
  startX: number;
  startY: number;
  lastX: number;
  lastY: number;
  moved: number;
}

export function Head({ onReady }: { onReady?: () => void }) {
  const gltf = useLoader(GLTFLoader, MODEL_URL, configureLoader);
  const placer = useRef<Group>(null);
  const tilt = useRef<Group>(null);
  const neck = useRef<Group>(null);

  // One-time model prep: monochrome materials, centring, node lookup, mixer.
  const rig = useMemo(() => {
    const scene = gltf.scene;
    let mouth = { value: 0 };
    scene.traverse((o) => {
      const mesh = o as Mesh;
      if (!mesh.isMesh) return;
      const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      mats.forEach((m) => {
        monochromize(m, { halftone: !m.name.startsWith("Eye") });
        if (m.name === "Face") mouth = addMouth(m);
      });
    });

    const box = new Box3().setFromObject(scene);
    const center = box.getCenter(new Vector3());
    const size = box.getSize(new Vector3());
    const maxDim = Math.max(size.x, size.y);

    const find = (name: string) => scene.getObjectByName(name) as Object3D;
    const eyes = [find("Eye_L"), find("Eye_R")].filter(Boolean);

    // The head turns on the neck (just above the chin), not around its middle.
    const skull = new Box3().setFromObject(find("HeadMesh") ?? scene);
    const skullCenter = skull.getCenter(new Vector3());
    const pivot = new Vector3(skullCenter.x, skull.min.y + 0.02, skullCenter.z);

    const mixer = new AnimationMixer(scene);
    const actions = new Map<AvatarClip, AnimationAction>();
    for (const clip of gltf.animations) {
      const action = mixer.clipAction(clip);
      action.setLoop(LoopOnce, 1);
      action.clampWhenFinished = false;
      actions.set(clip.name as AvatarClip, action);
    }
    return { scene, center, maxDim, pivot, eyes, mixer, actions, mouth };
  }, [gltf]);

  const motion = useRef({
    dragYaw: 0,
    dragPitch: 0,
    eyeYaw: 0,
    eyePitch: 0,
    hovered: false,
    lookAround: false,
    nextBlink: 1.5,
    nextIdle: 0,
    lastTap: 0,
    drag: null as DragState | null,
    // Speech: one syllable at a time, each a quick open-and-close of the jaw.
    mouth: 0,
    syllable: 0,
    syllableLength: 0.12,
    syllableOpen: 0,
    // 0..1, eases in while a reply is on its way.
    think: 0,
    thinkSpot: 0,
    // Thinking hard: short "hmm, no..." head shakes every couple of seconds.
    shakeStart: -10,
    nextShake: 0,
    baseYaw: 0,
    thinkX: 0,
    thinkY: 0,
    nextThinkSpot: 0,
    // Free gaze: small glances around "straight at you", held for a moment each.
    glanceX: 0,
    glanceY: 0,
    nextGlanceAt: 0,
  });

  const play = (clip: AvatarClip) => {
    const action = rig.actions.get(clip);
    if (!action) return;
    action.reset().play();
    if (clip === "LookAround") motion.current.lookAround = true;
    if (clip === "Nod" || clip === "Shake") stage.excite = Math.max(stage.excite, 0.6);
  };

  useEffect(() => {
    const onFinished = (e: { action: AnimationAction }) => {
      if (e.action.getClip().name === "LookAround") motion.current.lookAround = false;
    };
    rig.mixer.addEventListener("finished", onFinished);
    const unsubscribe = avatar.subscribe((event) => {
      if (event.type === "play") play(event.clip);
    });
    onReady?.();
    return () => {
      rig.mixer.removeEventListener("finished", onFinished);
      unsubscribe();
      rig.mixer.stopAllAction();
    };
  }, [rig]);

  // Drag to turn the head; a short press without movement is a tap.
  useEffect(() => {
    const onMove = (e: PointerEvent) => {
      const d = motion.current.drag;
      if (!d || e.pointerId !== d.id) return;
      const dx = e.clientX - d.lastX;
      const dy = e.clientY - d.lastY;
      d.lastX = e.clientX;
      d.lastY = e.clientY;
      d.moved = Math.max(d.moved, Math.hypot(e.clientX - d.startX, e.clientY - d.startY));
      motion.current.dragYaw = clamp(motion.current.dragYaw + dx * 0.008, -1.3, 1.3);
      motion.current.dragPitch = clamp(motion.current.dragPitch + dy * 0.006, -0.6, 0.6);
    };
    const onUp = (e: PointerEvent) => {
      const m = motion.current;
      const d = m.drag;
      if (!d || e.pointerId !== d.id) return;
      m.drag = null;
      document.documentElement.classList.remove("is-grabbing");
      if (e.type === "pointerup" && d.moved < 6) {
        const now = performance.now();
        if (now - m.lastTap < 320) {
          play("Shake");
          m.lastTap = 0;
        } else {
          play("Nod");
          play("Blink");
          m.lastTap = now;
        }
      }
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
    };
  }, [rig]);

  const onPointerDown = (e: ThreeEvent<PointerEvent>) => {
    if (fromControl(e.nativeEvent)) return;
    e.stopPropagation();
    const { clientX: x, clientY: y, pointerId: id } = e.nativeEvent;
    motion.current.drag = { id, startX: x, startY: y, lastX: x, lastY: y, moved: 0 };
    document.documentElement.classList.add("is-grabbing");
  };

  useFrame((state, delta) => {
    const p = placer.current;
    const t = tilt.current;
    if (!p || !t) return;
    const dt = Math.min(delta, 1 / 30);
    const m = motion.current;
    const time = state.clock.elapsedTime;
    const now = performance.now();

    // Placement from the responsive framing.
    // Placement from the responsive framing: the head's centre lands on stage.head,
    // the roll-neck hangs just below it.
    const targetScale = stage.headSize / rig.maxDim;
    const s = damp(p.scale.x, targetScale, 6, dt);
    p.scale.setScalar(s);
    p.position.set(
      damp(p.position.x, stage.head.x - rig.center.x * s, 6, dt),
      damp(p.position.y, stage.head.y - rig.center.y * s, 6, dt),
      -rig.center.z * s,
    );

    const { thinking, talking } = avatar.activity();

    // Where to look. By default straight at the visitor (the camera), with small natural
    // glances around it, never off towards the chat. The pointer is followed only while it is
    // over the head itself. Speaking holds the gaze steadier still.
    const calm = stage.reducedMotion;
    if (now > m.nextGlanceAt) {
      const spread = talking ? 0.05 : 0.16;
      m.glanceX = calm ? 0 : (Math.random() * 2 - 1) * spread;
      m.glanceY = calm ? 0 : (Math.random() * 2 - 1) * spread * 0.5;
      m.nextGlanceAt = now + (talking ? 1400 : 1800) + Math.random() * 2600;
    }
    let lookX = m.glanceX + (calm ? 0 : Math.sin(time * 0.31) * 0.04);
    let lookY = m.glanceY + (calm ? 0 : Math.sin(time * 0.23) * 0.03);
    if (m.hovered && !talking && !thinking && now - stage.lastMove < 3000) {
      lookX = stage.pointer.x - stage.headNdc.x;
      lookY = stage.pointer.y - stage.headNdc.y;
    }
    const idle = now - stage.lastMove > 5000;

    // Thinking: the eyes go up and aside, hopping between spots as if searching memory (with a
    // blink at each hop), the head tilts towards where it looks and the chin lifts a little.
    m.think = damp(m.think, thinking ? 1 : 0, thinking ? 5 : 2.5, dt);
    if (thinking && now > m.nextThinkSpot) {
      let next = Math.floor(Math.random() * THINK_SPOTS.length);
      if (next === m.thinkSpot) next = (next + 1) % THINK_SPOTS.length;
      m.thinkSpot = next;
      if (Math.random() < 0.6) play("Blink");
      m.nextThinkSpot = now + 700 + Math.random() * 900;
    }
    if (!thinking) m.nextThinkSpot = 0;
    const spot = THINK_SPOTS[m.thinkSpot];
    m.thinkX = damp(m.thinkX, spot[0], 9, dt);
    m.thinkY = damp(m.thinkY, spot[1], 9, dt);
    lookX += (m.thinkX - lookX) * m.think;
    lookY += (m.thinkY - lookY) * m.think;

    // Talking: syllables of random length and loudness, with the odd short pause.
    if (talking && !stage.reducedMotion) {
      m.syllable += dt;
      if (m.syllable >= m.syllableLength) {
        m.syllable = 0;
        m.syllableLength = 0.09 + Math.random() * 0.1;
        m.syllableOpen = Math.random() < 0.12 ? 0.05 : 0.35 + Math.random() * 0.65;
      }
    } else {
      m.syllable = 0;
      m.syllableOpen = 0;
    }
    const mouthTarget = m.syllableOpen * Math.sin((Math.PI * m.syllable) / m.syllableLength);
    m.mouth = damp(m.mouth, mouthTarget, 28, dt);
    rig.mouth.value = m.mouth;

    if (!m.drag) {
      m.dragYaw = damp(m.dragYaw, 0, 2.5, dt);
      m.dragPitch = damp(m.dragPitch, 0, 2.5, dt);
    }
    // While thinking the eyes lead and the head only partly follows, lagging behind them.
    const follow = 1 - 0.5 * m.think;
    const yaw = clamp(lookX * 0.55 * follow, -0.6, 0.6) + m.dragYaw;
    // A small nod with each syllable keeps speech from looking like a puppet's jaw; a slow
    // "hmm" bob while thinking.
    const hmm = calm ? 0 : Math.sin(time * 1.7) * 0.025 * m.think;
    const pitch = clamp(-lookY * 0.4 * follow, -0.3, 0.3) + m.dragPitch + m.mouth * 0.035 + hmm;
    m.baseYaw = damp(m.baseYaw, yaw, m.drag ? 14 : 3 + 1.5 * (1 - m.think), dt);
    if (thinking && !calm && now > m.nextShake) {
      m.shakeStart = time;
      m.nextShake = now + 1500 + Math.random() * 1300;
    }
    if (!thinking) m.nextShake = now + 350; // first shake soon after thinking starts
    // A burst of ~2 side-to-side swings, easing in and out, on top of the slow gaze.
    const sp = (time - m.shakeStart) / 0.8;
    const shake = sp >= 0 && sp <= 1 ? Math.sin(sp * Math.PI * 2 * 2.2) * Math.sin(sp * Math.PI) * 0.11 * m.think : 0;
    t.rotation.y = m.baseYaw + shake;
    t.rotation.x = damp(t.rotation.x, pitch, m.drag ? 14 : 4, dt);
    // Tilt towards the side the eyes are searching.
    t.rotation.z = damp(t.rotation.z, -yaw * 0.08 - m.thinkX * 0.16 * m.think, 3, dt);

    // Breathing: a gentle rise that carries the head with it.
    const breath = stage.reducedMotion ? 0 : Math.sin(time * 1.1);
    t.position.set(rig.pivot.x, rig.pivot.y + breath * 0.0025, rig.pivot.z);
    const n = neck.current;
    if (n) {
      // The collar follows part of the head's turn so the two read as one piece.
      n.rotation.y = damp(n.rotation.y, t.rotation.y * 0.45, 4, dt);
      n.rotation.z = damp(n.rotation.z, -t.rotation.y * 0.04, 4, dt);
      n.position.y = breath * 0.0025;
    }

    // Autonomous life: blinks and the occasional idle look-around.
    m.nextBlink -= dt;
    if (m.nextBlink <= 0) {
      play("Blink");
      m.nextBlink = 2.2 + Math.random() * 4;
    }
    if (idle && !thinking && !talking && !stage.reducedMotion && now > m.nextIdle) {
      play("LookAround");
      m.nextIdle = now + 9000 + Math.random() * 6000;
    }

    rig.mixer.update(dt);

    // Eyes lead the head (applied after the mixer so clips win when active).
    if (!m.lookAround) {
      m.eyeYaw = damp(m.eyeYaw, clamp(lookX * 0.9 - t.rotation.y * 0.6, -0.35, 0.35), 10, dt);
      m.eyePitch = damp(m.eyePitch, clamp(-lookY * 0.6 - t.rotation.x * 0.4, -0.25, 0.25), 10, dt);
      for (const eye of rig.eyes) eye.rotation.set(m.eyePitch, m.eyeYaw, 0);
    }

    stage.excite = damp(stage.excite, 0, 1.6, dt);
    stage.thinking = m.think;
  });

  return (
    <group ref={placer}>
      <group
        ref={tilt}
        onPointerDown={onPointerDown}
        onPointerOver={(e) => {
          e.stopPropagation();
          motion.current.hovered = true;
          document.documentElement.classList.add("is-grab");
        }}
        onPointerOut={() => {
          motion.current.hovered = false;
          document.documentElement.classList.remove("is-grab");
        }}
      >
        <primitive object={rig.scene} position={[-rig.pivot.x, -rig.pivot.y, -rig.pivot.z]} />
      </group>
      <RollNeck ref={neck} />
    </group>
  );
}
