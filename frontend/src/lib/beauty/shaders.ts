// GLSL ES 1.00 so the same shaders run on WebGL1 and WebGL2.
// Texture convention: v_uv.y = 0 is the top row of the photo in every texture;
// only the final pass to the screen flips (u_flipY = 1).

export const MAX_SLIM = 12; // 2 faces x 6 contour points
export const MAX_EYES = 4; // 2 faces x 2 eyes

const PRECISION = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
`;

export const VERTEX = `
attribute vec2 a_pos;
uniform float u_flipY;
varying vec2 v_uv;
void main() {
  float y = u_flipY > 0.5 ? 0.5 - a_pos.y * 0.5 : 0.5 + a_pos.y * 0.5;
  v_uv = vec2(a_pos.x * 0.5 + 0.5, y);
  gl_Position = vec4(a_pos, 0.0, 1.0);
}
`;

/**
 * One direction of a separable bilateral filter: averages neighbours that
 * have a similar colour, so pores and blemishes blur but edges stay sharp.
 * Skips pixels outside the skin mask to save work.
 */
export const BILATERAL = `${PRECISION}
varying vec2 v_uv;
uniform sampler2D u_tex;
uniform sampler2D u_mask;
uniform vec2 u_texel;
uniform vec2 u_dir;
uniform float u_sigmaR;
void main() {
  vec4 c0 = texture2D(u_tex, v_uv);
  if (texture2D(u_mask, v_uv).r < 0.004) {
    gl_FragColor = c0;
    return;
  }
  float inv2r = 1.0 / (2.0 * u_sigmaR * u_sigmaR);
  vec3 sum = c0.rgb;
  float wsum = 1.0;
  for (int i = 1; i <= 8; i++) {
    float fi = float(i);
    float ws = exp(-fi * fi / 40.5);
    vec2 off = u_dir * fi * u_texel;
    vec3 a = texture2D(u_tex, v_uv + off).rgb;
    vec3 b = texture2D(u_tex, v_uv - off).rgb;
    vec3 da = a - c0.rgb;
    vec3 db = b - c0.rgb;
    float wa = ws * exp(-dot(da, da) * inv2r);
    float wb = ws * exp(-dot(db, db) * inv2r);
    sum += a * wa + b * wb;
    wsum += wa + wb;
  }
  gl_FragColor = vec4(sum / wsum, 1.0);
}
`;

/** Skin smoothing with texture kept, whitening, rosiness and sharpening. */
export const COMPOSITE = `${PRECISION}
varying vec2 v_uv;
uniform sampler2D u_orig;
uniform sampler2D u_smooth;
uniform sampler2D u_mask;
uniform vec2 u_texel;
uniform float u_smooth_amt;
uniform float u_keep_texture;
uniform float u_whiten;
uniform float u_rosy;
uniform float u_sharpen;

// Soft skin-colour likelihood in YCbCr (BT.601). Dark brown hair has skin-like
// Cb/Cr too, so dark pixels are ruled out by luminance.
float skinLikelihood(vec3 c) {
  float y = dot(c, vec3(0.299, 0.587, 0.114));
  float cb = 0.5 + dot(c, vec3(-0.168736, -0.331264, 0.5));
  float cr = 0.5 + dot(c, vec3(0.5, -0.418688, -0.081312));
  float s = smoothstep(0.26, 0.31, cb) * (1.0 - smoothstep(0.50, 0.55, cb))
          * smoothstep(0.50, 0.54, cr) * (1.0 - smoothstep(0.69, 0.74, cr));
  return s * smoothstep(0.2, 0.36, y);
}

void main() {
  vec3 o = texture2D(u_orig, v_uv).rgb;
  vec3 s = texture2D(u_smooth, v_uv).rgb;
  float region = texture2D(u_mask, v_uv).r;
  float likely = skinLikelihood(o);
  float skin = region * mix(0.35, 1.0, likely);

  // Smoothing: blend toward the bilateral result but keep some fine detail.
  vec3 smoothed = s + (o - s) * u_keep_texture;
  vec3 c = mix(o, smoothed, clamp(skin * u_smooth_amt, 0.0, 1.0));

  // Whitening: log curve that lifts the tones of skin. Full strength on
  // skin-coloured pixels of the face, less on neck and arms (skin colour
  // outside the mask). Inside the face a small floor covers skin under
  // coloured light, but never dark pixels: hair, brows, pupils.
  if (u_whiten > 0.001) {
    float beta = 1.0 + u_whiten * 3.0;
    vec3 w = log(c * (beta - 1.0) + 1.0) / log(beta);
    float bright = smoothstep(0.2, 0.36, dot(o, vec3(0.299, 0.587, 0.114)));
    float weight = max(region * 0.3 * bright, likely * max(region, 0.45));
    c = mix(c, w, weight);
  }

  // Rosiness: a little warmer and pinker on skin.
  c = mix(c, c * vec3(1.05, 0.975, 0.985) + vec3(0.012, 0.0, 0.004), skin * u_rosy);

  // Sharpening (unsharp mask), mostly away from skin: eyes, hair, clothes.
  if (u_sharpen > 0.001) {
    vec3 n = texture2D(u_orig, v_uv + vec2(0.0, u_texel.y)).rgb
           + texture2D(u_orig, v_uv - vec2(0.0, u_texel.y)).rgb
           + texture2D(u_orig, v_uv + vec2(u_texel.x, 0.0)).rgb
           + texture2D(u_orig, v_uv - vec2(u_texel.x, 0.0)).rgb;
    vec3 highPass = o - n * 0.25;
    c += highPass * u_sharpen * 1.6 * (1.0 - skin * 0.75);
  }

  gl_FragColor = vec4(clamp(c, 0.0, 1.0), 1.0);
}
`;

/**
 * Geometry: face slimming (local translation) and big eyes (local
 * magnification), as an inverse mapping: for each output pixel, find where
 * to sample from. Both fall off as (1 - d²/r²)², whose slope is zero at the
 * circle's edge, so there is no visible seam. (Gustafsson's classic falloff
 * jumps from 0 to ~0.6 within a pixel of the edge when the displacement is
 * small compared with the radius, which is exactly the slimming case.)
 */
export const WARP = `${PRECISION}
#define MAX_SLIM ${MAX_SLIM}
#define MAX_EYES ${MAX_EYES}
varying vec2 v_uv;
uniform sampler2D u_tex;
uniform vec2 u_size;
uniform vec4 u_slim[MAX_SLIM];    // xy: contour point, zw: displacement (px)
uniform float u_slim_r[MAX_SLIM]; // radius (px)
uniform int u_slim_count;
uniform vec4 u_eyes[MAX_EYES];    // xy: eye centre, z: radius (px), w: strength
uniform int u_eye_count;

void main() {
  vec2 p = v_uv * u_size;
  for (int i = 0; i < MAX_SLIM; i++) {
    if (i >= u_slim_count) break;
    vec4 s = u_slim[i];
    float r2 = u_slim_r[i] * u_slim_r[i];
    vec2 dv = p - s.xy;
    float d2 = dot(dv, dv);
    if (d2 < r2) {
      float f = 1.0 - d2 / r2;
      p -= f * f * s.zw;
    }
  }
  for (int i = 0; i < MAX_EYES; i++) {
    if (i >= u_eye_count) break;
    vec4 e = u_eyes[i];
    vec2 dv = p - e.xy;
    float r2 = e.z * e.z;
    float d2 = dot(dv, dv);
    if (d2 < r2) {
      float f = 1.0 - d2 / r2;
      p = e.xy + dv * (1.0 - f * f * e.w);
    }
  }
  gl_FragColor = texture2D(u_tex, p / u_size);
}
`;
