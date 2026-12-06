import type { Material } from "three";

/**
 * Where the lips meet on the face texture (glTF UVs: v grows downwards).
 * Measured on the baked face texture (1024x512): the lip line runs from
 * x≈530 to x≈677 at y≈391.
 */
const MOUTH = { u: 0.586, v: 0.764, halfWidth: 0.075 };

/** How far the lower lip drops when fully open, in the head mesh's local units (head ≈ 2 units tall). */
const DROP = 0.11;

const f = (n: number) => n.toFixed(4);

/**
 * Gives the painted face a working mouth, with no rig or morph targets:
 *
 *  - vertex: below the lip line, the lower lip and chin drop by `uMouth * DROP`
 *    (most at the centre of the mouth, none at the corners), the upper lip lifts a little;
 *  - fragment: the triangles that stretch across the lip line, the gap, are inked dark,
 *    so the mouth reads as opening rather than the skin stretching.
 *
 * Patches on top of whatever `onBeforeCompile` the material already has (the monochrome look).
 * Returns the uniform to drive: 0 = closed, 1 = wide open.
 */
export function addMouth(material: Material) {
  // One uniform per material, even if the model is prepared twice (React StrictMode,
  // or the stage remounting with the cached GLB): the compiled shader and the animator must share it.
  const uMouth: { value: number } = (material.userData.mouth ??= { value: 0 });
  const previous = material.onBeforeCompile.bind(material);
  const previousKey = material.customProgramCacheKey.bind(material);

  material.onBeforeCompile = (shader, renderer) => {
    previous(shader, renderer);
    shader.uniforms.uMouth = uMouth;

    shader.vertexShader = shader.vertexShader
      .replace(
        "#include <common>",
        ["#include <common>", "uniform float uMouth;", "varying float vMouthSplit;", "varying float vMouthAcross;"].join("\n"),
      )
      .replace(
        "#include <begin_vertex>",
        /* glsl */ `#include <begin_vertex>
        {
          float dv = uv.y - ${f(MOUTH.v)};                       // > 0 below the lip line
          float du = (uv.x - ${f(MOUTH.u)}) / ${f(MOUTH.halfWidth)};
          float across = clamp(1.0 - du * du, 0.0, 1.0);          // 1 mid-mouth, 0 at the corners
          // The jaw: wider below the lips, fading out towards the bottom of the chin.
          float duJaw = (uv.x - ${f(MOUTH.u)}) / (${f(MOUTH.halfWidth)} + max(dv, 0.0) * 1.2);
          float jawAcross = clamp(1.0 - duJaw * duJaw, 0.0, 1.0);
          float lower = smoothstep(-0.002, 0.005, dv);
          float jaw = lower * jawAcross * (1.0 - smoothstep(0.09, 0.19, dv));
          float upper = (1.0 - lower) * across * (1.0 - smoothstep(0.012, 0.035, -dv));
          transformed.y += uMouth * ${f(DROP)} * (0.18 * upper - jaw);
          transformed.z -= uMouth * ${f(DROP)} * 0.25 * jaw;     // the jaw swings back a touch
          vMouthSplit = lower;
          vMouthAcross = across;
        }`,
      );

    shader.fragmentShader = shader.fragmentShader
      .replace(
        "#include <common>",
        ["#include <common>", "uniform float uMouth;", "varying float vMouthSplit;", "varying float vMouthAcross;"].join("\n"),
      )
      .replace(
        "#include <map_fragment>",
        /* glsl */ `#include <map_fragment>
        {
          // Inside the gap the split weight is part-way between 0 (upper lip) and 1 (lower lip).
          float gap = 4.0 * vMouthSplit * (1.0 - vMouthSplit);
          float inside = smoothstep(0.15, 0.6, gap) * smoothstep(0.05, 0.35, vMouthAcross);
          diffuseColor.rgb *= 1.0 - 0.95 * inside * smoothstep(0.02, 0.25, uMouth);
        }`,
      );
  };
  material.customProgramCacheKey = () => `${previousKey()}-mouth`;
  material.needsUpdate = true;
  return uMouth;
}
