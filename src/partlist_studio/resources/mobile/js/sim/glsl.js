// The shaders of the 3D pictures (WebGL2, GLSL 3.00). Lengths on the part and the floor are millimetres, Z is up,
// the room of the light is in metres. Nothing is loaded: concrete, mill scale and the workshop are computed here.

export const DIRS = 32; // directions the light of the room is sampled in (one small shadow map each)
export const KINDS = 8; // different finishes in one model

const HEAD = `precision highp float;
precision highp int;
precision highp sampler2D;
precision highp sampler2DShadow;
`;

// ---- noise: integer hashes, the same on every GPU -----------------------------------------------------------------
const NOISE = `
uvec2 mixer(uvec2 v) {
  v = v * 1664525u + 1013904223u;
  v.x += v.y * 1664525u; v.y += v.x * 1664525u;
  v ^= v >> 16u;
  v.x += v.y * 1664525u; v.y += v.x * 1664525u;
  return v ^ (v >> 16u);
}
vec2 rnd(ivec2 p) { return vec2(mixer(uvec2(p)) >> 8u) * (1. / 16777216.); }
vec2 rnd(ivec2 p, int k) { return rnd(p + ivec2(k * 1031, k * 2099)); }
ivec2 wrapped(ivec2 p, ivec2 n) { return n.x > 0 ? ivec2(p.x - n.x * int(floor(float(p.x) / float(n.x))), p.y - n.y * int(floor(float(p.y) / float(n.y)))) : p; }
// gradient noise, about -1..1; n > 0: repeats after n cells
float noise(vec2 p, ivec2 n) {
  vec2 i = floor(p), f = p - i;
  ivec2 c = ivec2(i);
  vec2 u = f * f * f * (f * (f * 6. - 15.) + 10.);
  vec2 g00 = rnd(wrapped(c, n)) * 2. - 1., g10 = rnd(wrapped(c + ivec2(1, 0), n)) * 2. - 1.;
  vec2 g01 = rnd(wrapped(c + ivec2(0, 1), n)) * 2. - 1., g11 = rnd(wrapped(c + ivec2(1, 1), n)) * 2. - 1.;
  float a = dot(g00, f), b = dot(g10, f - vec2(1, 0)), d = dot(g01, f - vec2(0, 1)), e = dot(g11, f - vec2(1, 1));
  return mix(mix(a, b, u.x), mix(d, e, u.x), u.y) * 1.55;
}
`;

// a triangle over the whole target
export const FULL_VERT = `${HEAD}
in vec3 position;
out vec2 vUv;
void main() { vUv = position.xy * .5 + .5; gl_Position = vec4(position.xy, 1., 1.); }
`;

// ---- worn workshop concrete around the part, in real size ------------------------------------------------------------
// r = brightness (square root), g = how much of the dark skin is worn off, b = gloss, a = greenish .. reddish grey
export const FLOOR_FRAG = `${HEAD}${NOISE}
in vec2 vUv;
out vec4 outColor;
uniform vec4 uArea;   // middle x y and half size of the piece of floor
uniform vec2 uSeed;   // every part lies on its own place
uniform vec4 uJoint;  // a joint of two slabs: direction, distance, 1 = there is one
uniform float uWorn;  // how much of the dark skin is worn off
float texel;
float cloud(vec2 p, float wave, int oct, float gain) {
  float a = 1., s = 0., n = 0.;
  for (int i = 0; i < oct; i += 1) {
    float f = smoothstep(1.1, 2.6, wave / texel);
    if (f > 0.) s += a * f * noise(p / wave, ivec2(0));
    n += a;
    p = mat2(.8, .6, -.6, .8) * p + 137.3;
    wave *= .5; a *= gain;
  }
  return s / n;
}
// marks of the power trowel: short arcs of fine lines
float swirls(vec2 p, float cell, int k) {
  ivec2 c = ivec2(floor(p / cell));
  float s = 0.;
  for (int j = -1; j <= 1; j += 1) for (int i = -1; i <= 1; i += 1) {
    ivec2 at = c + ivec2(i, j);
    vec2 r = rnd(at, k), q = rnd(at, k + 1);
    vec2 d = p - (vec2(at) + r) * cell;
    float R = cell * (.25 + .65 * q.x), l = length(d);
    float off = abs(l - R) / (cell * .2);
    if (off > 1.) continue;
    float turn = atan(d.y, d.x) - q.y * 6.2832;
    turn = abs(turn - 6.2832 * floor(turn / 6.2832 + .5));
    float on = (1. - off * off) * smoothstep(1.25, .35, turn);
    float w = max(5., texel * 2.2);
    s += on * (noise(vec2(l / w, turn * 2. + r.x * 9.), ivec2(0)) + .6 * noise(vec2(l / (w * 2.7), turn * 1.3 + 40.), ivec2(0)));
  }
  return s;
}
// single scratches; k: another set
float scratches(vec2 p, float cell, float width, int k) {
  ivec2 c = ivec2(floor(p / cell));
  float s = 0.;
  for (int j = -1; j <= 1; j += 1) for (int i = -1; i <= 1; i += 1) {
    ivec2 at = c + ivec2(i, j);
    vec2 r = rnd(at, k), q = rnd(at, k + 1);
    float a = q.x * 3.1416;
    vec2 d = p - (vec2(at) + r) * cell;
    d = vec2(d.x * cos(a) + d.y * sin(a), d.y * cos(a) - d.x * sin(a));
    float len = cell * (.15 + .75 * q.y);
    float w = max(width * (.4 + r.y), texel * .7);
    float y = abs(d.y + d.x * d.x * (r.x - .5) * .6 / cell);
    s = max(s, smoothstep(w * 1.6, w * .3, y) * smoothstep(len, len * .4, abs(d.x)) * min(1., width / w) * (.3 + .7 * r.x));
  }
  return s;
}
// drops of oil and dirt with ragged borders
float stains(vec2 p, float cell, int k) {
  ivec2 c = ivec2(floor(p / cell));
  float s = 0.;
  float rag = cloud(p, cell * .09, 3, .6);
  for (int j = -1; j <= 1; j += 1) for (int i = -1; i <= 1; i += 1) {
    ivec2 at = c + ivec2(i, j);
    vec2 r = rnd(at, k), q = rnd(at, k + 1);
    if (q.x > .3) continue;
    float R = cell * (.015 + .05 * q.y * q.y) * (1. + rag * 1.6);
    vec2 d = p - (vec2(at) + r) * cell;
    d.x *= 1. + r.y;
    s = max(s, smoothstep(R * 1.35, R * .55, length(d)) * (.5 + .5 * r.x));
  }
  return s;
}
void main() {
  texel = 2. * uArea.z * fwidth(vUv.x);
  vec2 w = uArea.xy + (vUv * 2. - 1.) * uArea.z;
  vec2 p = w + uSeed;
  float big = cloud(p, 1700., 3, .55);
  float mid = cloud(p + 311., 420., 6, .56);
  float hue = cloud(p + 2300., 980., 5, .62) * 1.3;
  // wisps: noise drawn out along lines that wander
  vec2 bent = p + 60. * vec2(cloud(p + 40., 520., 3, .5), cloud(p + 90., 610., 3, .5));
  vec2 a = mat2(.94, .34, -.34, .94) * bent, b = mat2(.45, -.89, .89, .45) * bent;
  float wispA = cloud(a * vec2(.16, 1.), 42., 5, .72), wispB = cloud(b * vec2(.20, 1.) + 55., 34., 5, .72);
  float turnTo = smoothstep(-.25, .25, cloud(p + 7000., 900., 2, .5));
  float wisp = mix(wispA, wispB, turnTo);
  // the dark dense skin of the concrete is worn off in flecks (GRAIN_FRAG): here and there, in some fields nearly all of it
  float arcs = swirls(p, 430., 3) + .7 * swirls(p * 1.03 + 700., 260., 9);
  float field = cloud(p + 5000., 620., 6, .70) * 1.9 + big * .5 + wisp * .50 + arcs * .14;
  float wear = (field - uWorn) * .95;
  float thin = scratches(p, 340., 1.1, 21) + .8 * scratches(p + 91., 130., .5, 27);
  float dark = scratches(p + 400., 900., 5., 33);
  float drops = stains(p, 680., 41);
  float dust = cloud(p + 77., 30., 5, .75);
  float v = .243 + big * .075 + mid * .165 + wisp * .052 + dust * .050;
  v += arcs * .019 + thin * .060;
  v *= 1. - dark * .16;
  // relief seen in the light of the windows
  float h = dust * .6 + wisp * .5 + arcs * .35 - thin * .3;
  v += clamp((dFdx(h) * .7 - dFdy(h) * .6) * .085, -.045, .045);
  float gloss = clamp(.55 + big * .3 + mid * .3, 0., 1.);
  v = mix(v, v * .40 + .015, drops); gloss = mix(gloss, .8, drops); wear -= drops * 1.2;
  if (uJoint.w > 0.) {
    float d = dot(w, uJoint.xy) - uJoint.z + cloud(p + 60., 240., 4, .55) * 5.;
    float side = smoothstep(-6., 6., d);
    v *= 1. - side * .10; wear -= side * .35; hue -= side * .35;
    float r = max(2.6, texel * .8);
    float line = smoothstep(r * 1.7, r * .5, abs(d)) * min(1., 3.2 / r) * (.75 + .5 * mid);
    v *= 1. - line * .58;
    v += smoothstep(r * 5., r * 1.5, abs(d)) * (1. - line) * .015;
  }
  outColor = vec4(sqrt(clamp(v, .01, 1.)), clamp(.5 + wear * .5, 0., 1.), gloss, clamp(.5 + hue * .62, 0., 1.));
}
`;

// the fine grain of the floor, a tile of 400 mm that repeats
// r = grit, g = the order in which the skin wears off, b = light grains, a = pores
export const GRAIN_FRAG = `${HEAD}${NOISE}
in vec2 vUv;
out vec4 outColor;
float oct(vec2 p, float n) { return noise(p * n, ivec2(int(n))); }
void main() {
  vec2 p = vUv;
  vec2 q = p + vec2(oct(p + .6, 11.), oct(p + .2, 13.)) * .006;
  float n1 = oct(q, 43.), n2 = oct(q + .31, 97.), n3 = oct(q + .77, 199.), n4 = oct(q + .13, 379.);
  float g = n1 * .12 + n2 * .34 + n3 * .46 + n4 * .46;
  float fleck = n1 * .16 + n2 * .34 + abs(n2 - n1) * .3 - .1 + n3 * .60 + n4 * .52;
  vec2 c = p * 110.; ivec2 k = ivec2(floor(c));
  float bright = 0., pit = 0.;
  for (int j = -1; j <= 1; j += 1) for (int i = -1; i <= 1; i += 1) {
    ivec2 at = k + ivec2(i, j);
    vec2 r = rnd(wrapped(at, ivec2(110))), e = rnd(wrapped(at, ivec2(110)), 5);
    float d = length(c - vec2(at) - r), s = .09 + .26 * e.y * e.y;
    float on = smoothstep(s * 1.4, s * .6, d);
    if (e.x < .10) bright = max(bright, on); else if (e.x > .90) pit = max(pit, on);
  }
  outColor = vec4(.5 + .5 * g, .5 + .42 * fleck, bright, pit);
}
`;

// what rolling, storing and handling leave on steel; repeats; u runs along the rolling direction
// r = clouds of the scale, g = streaks, b = specks, a = scratches
export const METAL_FRAG = `${HEAD}${NOISE}
in vec2 vUv;
out vec4 outColor;
float per(vec2 p, vec2 n) { return noise(p * n, ivec2(n)); }
void main() {
  vec2 p = vUv;
  float c = per(p, vec2(3.)) * .5 + per(p + .37, vec2(7.)) * .30 + per(p + .11, vec2(15.)) * .22 + per(p + .71, vec2(31.)) * .16 + per(p + .53, vec2(67.)) * .12;
  float bend = p.y + per(p + .2, vec2(2., 3.)) * .012;
  vec2 q = vec2(p.x, bend);
  float s = per(q, vec2(2., 23.)) * .34 + per(q + .43, vec2(3., 61.)) * .36 + per(q + .17, vec2(5., 139.)) * .34 + per(q + .83, vec2(9., 251.)) * .30;
  vec2 g = p * 44.; ivec2 k = ivec2(floor(g));
  float spot = 0.;
  for (int j = -1; j <= 1; j += 1) for (int i = -1; i <= 1; i += 1) {
    ivec2 at = wrapped(k + ivec2(i, j), ivec2(44));
    vec2 r = rnd(at, 3), w = rnd(at, 4);
    float d = length(g - vec2(k + ivec2(i, j)) - r), z = .05 + .20 * w.y * w.y * w.y;
    d += per(p + .4, vec2(97.)) * .10;
    if (w.x < .22) spot = max(spot, smoothstep(z * 1.5, z * .4, d) * (.4 + .6 * r.y));
  }
  float scr = 0.;
  for (int n = 0; n < 46; n += 1) {
    vec2 r = rnd(ivec2(n, 71)), w = rnd(ivec2(n, 72)), e = rnd(ivec2(n, 73));
    vec2 d = p - r; d -= floor(d + .5);
    float a = n < 34 ? (w.x - .5) * .5 : w.x * 3.1416;
    d = vec2(d.x * cos(a) + d.y * sin(a), d.y * cos(a) - d.x * sin(a));
    float len = .04 + .20 * w.y * w.y;
    float wd = .0011 + .0012 * e.y;
    scr = max(scr, smoothstep(wd * 1.5, wd * .3, abs(d.y + d.x * d.x * (e.x - .5) * .5)) * smoothstep(len, len * .3, abs(d.x)) * (.25 + .75 * e.x));
  }
  outColor = vec4(clamp(.5 + .55 * c, 0., 1.), clamp(.5 + .52 * s, 0., 1.), spot, scr);
}
`;

// ---- the light: a workshop hall with roof windows, open doors and louvres ------------------------------------------------
// The mirror image of the hall at a place p (metres) in a direction r, blurred by the lobe of a rough surface
// (s = half its width as a tangent). Everything is a soft-edged box, so the blur is exact and costs no texture; the hall has
// real distances, so the reflections slide along a long part as they do on real steel. Kept the same in light.js (hall()).
const HALL = `
uniform vec2 uTurn;
uniform float uGain;
float inside(float x, float c, float h, float b) { return clamp((min(x + b, c + h) - max(x - b, c - h)) / (2. * b), 0., 1.); }
float window(float x, float c, float h, float b) { return .5 * inside(x, c, h, b) + .5 * inside(x, c, h, b * .5); }
vec3 hall(vec3 p, vec3 r, float s) {
  vec3 q = vec3(uTurn.x * p.x - uTurn.y * p.y, uTurn.y * p.x + uTurn.x * p.y, p.z);
  vec3 d = vec3(uTurn.x * r.x - uTurn.y * r.y, uTurn.y * r.x + uTurn.x * r.y, r.z);
  // roof
  float up = max(d.z, .02), t = (6.4 - q.z) / up;
  vec2 c = q.xy + d.xy * t;
  float w = .015 + t * s, lx = d.x / up, ly = d.y / up;
  float cr = c.y * .956 + c.x * .292, al = c.x * .956 - c.y * .292;
  float la = ly * .956 + lx * .292, lb = lx * .956 - ly * .292;
  float bc = w * sqrt(1. + la * la), ba = w * sqrt(1. + lb * lb);
  float sky = window(cr, 7.6, .95, bc) * 1.25 + window(cr, 1.9, .80, bc) * .95 + window(cr, -3.8, .80, bc) * .80 + window(cr, 13.3, .80, bc) * .9;
  float rib = al / 1.35; rib = abs(rib - floor(rib + .5)) * 1.35;
  sky *= 1. - .8 * mix(window(rib, 0., .06, max(ba, .02)), .09, smoothstep(.3, .7, ba));
  vec3 roof = vec3(.355, .347, .335) + sky * vec3(4.88, 5.2, 5.4);
  float isRoof = window(c.x, 0., 12., w * sqrt(1. + lx * lx)) * window(c.y, 3., 14., w * sqrt(1. + ly * ly));
  // walls: a round hall of 13 m
  vec2 o = q.xy - vec2(0., 3.);
  float A = max(dot(d.xy, d.xy), 1e-4), B = dot(o, d.xy);
  float tw = (sqrt(max(B * B - A * (dot(o, o) - 169.), 0.)) - B) / A;
  vec2 hit = o + d.xy * tw;
  float z = q.z + d.z * tw, az = atan(hit.x, hit.y), bz = .03 + tw * s, by = .004 + tw * s / 13.;
  float door1 = window(az, .80, .20, by) * window(z, 1.9, 2.1, bz);
  float door2 = window(az, -1.42, .26, by) * window(z, 1.8, 2.0, bz);
  float louvre = window(z, 5.0, .7, bz) * (.35 + .65 * window(az, .1, 1.3, by));
  float gear = window(z, .4, 1.1, bz) * (.6 + .4 * window(az, -.35, .3, by));
  vec3 wall = vec3(.30, .293, .28) * (1. - .55 * gear) + (door1 * 5.4 + door2 * 5.8) * vec3(1., 1.02, 1.03) + louvre * vec3(1.25, 1.32, 1.36);
  wall = mix(wall, vec3(.26, .255, .24), window(z, -6., 6., bz));
  return mix(wall, roof, d.z > 0. ? isRoof : 0.) * uGain;
}
`;

// ---- from light to the picture: exposure, film curve, a little lens and sensor ------------------------------------------
const PICTURE = `
uniform vec4 uLook;   // exposure, vignette, grain, saturation
uniform vec4 uSize;   // size in pixels, 1 / size
uniform vec3 uTint;
vec3 film(vec3 x) { // straight in the middle, soft toe and shoulder
  x = max(x, 0.);
  vec3 toe = .22 * pow(x / .22, vec3(1.36));
  vec3 sh = 1. - .44 * exp(-(x - .56) / .44);
  vec3 a = 1. - smoothstep(0., .22, x), b = step(.56, x);
  return toe * a + x * (1. - a) * (1. - b) + sh * b;
}
float grain(vec2 p) { // two random numbers added: no pattern to be seen
  uvec2 v = uvec2(p) * uvec2(1664525u, 22695477u) + 1013904223u;
  v.x += v.y * 1664525u; v.y += v.x * 1664525u; v ^= v >> 16u; v.x += v.y * 1664525u; v.y += v.x * 1664525u; v ^= v >> 16u;
  return float(v.x >> 8u) / 16777216. + float(v.y >> 8u) / 16777216. - 1.;
}
vec3 picture(vec3 c, vec2 px) {
  vec2 q = px * uSize.zw - .5;
  q.x *= mix(1., uSize.x * uSize.w, .5);
  c *= uLook.x * uTint * (1. - uLook.y * smoothstep(.05, .75, dot(q, q) * 1.6));
  float l = dot(c, vec3(.2126, .7152, .0722));
  c = film(mix(vec3(l), c, uLook.w));
  c = mix(c * 12.92, 1.055 * pow(max(c, vec3(1e-5)), vec3(1. / 2.4)) - .055, step(.0031308, c));
  return c + grain(px) * uLook.z * (.6 + .4 * smoothstep(.5, .1, l));
}
`;

// ---- shadow maps: the part seen from one direction of the light ----------------------------------------------------------
export const DEPTH_VERT = `${HEAD}
in vec3 position;
uniform vec4 uA, uB, uC;  // across, up and away from the light, each 0..1 over the part
void main() { vec4 p = vec4(position, 1.); gl_Position = vec4(vec3(dot(p, uA), dot(p, uB), dot(p, uC)) * 2. - 1., 1.); }
`;
export const DEPTH_FRAG = `${HEAD}
out vec4 outColor;
void main() { outColor = vec4(1.); }
`;

// the light that reaches the floor, added up over the directions
export const SHADE_FRAG = `${HEAD}
in vec2 vUv;
out vec4 outColor;
uniform vec4 uBox;       // middle and half size of the piece of floor
uniform vec4 uDir[${DIRS}], uTA[${DIRS}], uTB[${DIRS}];
uniform vec4 uMid;       // middle of the part, 1 / depth of the tiles
uniform vec4 uTile;      // tiles in a row, 1 / tiles in a row, 1 / rows, pixels of a tile
uniform ivec2 uRange;
uniform sampler2DShadow uDepths;
void main() {
  vec4 p = vec4(uBox.xy + (vUv * 2. - 1.) * uBox.zw, 0., 1.);
  float got = 0., all = 0.;
  for (int i = uRange.x; i < uRange.y; i += 1) {
    vec4 d = uDir[i];
    float w = d.w * d.z;
    vec2 t = vec2(dot(p, uTA[i]), dot(p, uTB[i]));
    float v = 1.;
    if (t.x > 0. && t.x < 1. && t.y > 0. && t.y < 1.) {
      t = (vec2(float(i % int(uTile.x)), floor(float(i) * uTile.y)) + t) * uTile.yz;
      v = texture(uDepths, vec3(t, .5 - (dot(p.xyz - uMid.xyz, d.xyz) - .4) * uMid.w)); // .4 mm: no light under a plate
    }
    got += w * v; all += w;
  }
  outColor = vec4(got, all, 0., 1.);
}
`;

// ---- the part --------------------------------------------------------------------------------------------------------------
export const PART_VERT = `${HEAD}
in vec3 position;
in vec3 normal;
in vec3 rim;
in vec4 tag;
in vec2 fold;
uniform vec4 uVP[4];
out vec3 vP;
out vec3 vN;
out vec3 vRim;
out vec2 vFold;
flat out vec4 vTag;
void main() {
  vec4 p = vec4(position, 1.);
  vP = position; vN = normal; vRim = rim; vTag = tag; vFold = fold;
  gl_Position = vec4(dot(p, uVP[0]), dot(p, uVP[1]), dot(p, uVP[2]), dot(p, uVP[3]));
}
`;

export const PART_FRAG = `${HEAD}
in vec3 vP;
in vec3 vN;
in vec3 vRim;
in vec2 vFold;
flat in vec4 vTag;
out vec4 outColor;
uniform vec3 uEye;
uniform vec4 uF0[${KINDS}];   // mirror colour, roughness
uniform vec4 uKd[${KINDS}];   // colour of the body, bumps of the surface
uniform vec4 uHow[${KINDS}];  // streaks, clouds, specks, pattern (1 clear coat, 2 checker, 3 holes, 4 zinc, 5 rust)
uniform vec4 uDir[${DIRS}], uTA[${DIRS}], uTB[${DIRS}];
uniform vec4 uMid, uTile;
uniform ivec2 uDirs;    // the first of the directions used for this picture, how many
uniform sampler2DShadow uDepths;
uniform sampler2D uMetal, uShade;
uniform vec4 uBox;
uniform vec4 uMode;     // 1 = picture ready for the screen, frame number, lobe of the reflected directions, 1 = plain (technical look)
uniform vec4 uLine;     // colour of the drawn edges, their strength
uniform vec4 uSheet;    // how far from a bend the die leaves its line, 0 small .. 1 big part, waves of the sheet, half width with rolled edges
uniform vec3 uFloorColor;
${HALL}${PICTURE}
// a big sheet is never quite flat: how far it leans along and across
vec2 waves(vec2 p) {
  p *= .00628;
  return vec2(sin(p.x * 1.1 + p.y * .7 + 1.4 * sin(p.y * .9 + p.x * .3)) * .65 + sin(p.x * 2.3 - p.y * 1.6 + 4.) * .35,
    sin(p.y * 1.9 + p.x * .5 + 2.7 + 1.2 * sin(p.x * .8)) * .65 + sin(p.y * 3.4 + p.x * 1.2 + .6) * .35);
}
float hash1(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
float floorLight(vec2 p) {
  vec2 t = (p - uBox.xy) / uBox.zw;
  vec2 s = texture(uShade, t * .5 + .5).xy;
  return mix(1., s.x / max(s.y, 1e-4), smoothstep(1., .88, max(abs(t.x), abs(t.y))));
}
void main() {
  int k = int(vTag.x + .5);
  vec4 f0 = uF0[k], kd = uKd[k], how = uHow[k];
  float cut = vTag.z * (1. - uMode.w);
  vec3 N = normalize(gl_FrontFacing ? vN : -vN);
  vec3 V = normalize(uEye - vP);
  vec3 dx = dFdx(vP), dy = dFdy(vP);
  float px = max(length(dx), length(dy));            // millimetres in a pixel
  float nv = dot(N, V);
  if (nv < .02) { N = normalize(N + V * (.02 - nv)); nv = .02; }
  vec3 Ng = N;
  float calm = smoothstep(.0, .30, nv);                // seen along the face its bumps would only sparkle

  // two flat projections of the steel textures, the streaks run along the axis of the face
  vec3 U = vec3(equal(ivec3(int(vTag.y + .5)), ivec3(0, 1, 2))), B = U.zxy, C = U.yzx;
  float nb = abs(dot(N, B)), nc = abs(dot(N, C));
  nb *= nb * nb; nc *= nc * nc;
  float wb = nb / max(nb + nc, 1e-6);
  float u = dot(vP, U), ux = dot(dx, U), uy = dot(dy, U);
  vec2 vb = vec2(dot(vP, C), 0.), vc = vec2(dot(vP, B), 0.);
  vec2 off = vec2(vTag.w * .37 + .13, vTag.w * .61 + .29);
  vec4 big = vec4(0.), mid = vec4(0.), sml = vec4(0.);
  float large = uSheet.y;
  vec3 q1 = 1. / mix(vec3(1250., 330., 900.), vec3(5200., 1150., 1700.), large), q2 = cut > .5 ? vec3(1. / 90., 1. / 46., 1. / 60.) : vec3(1. / 260., 1. / 120., 1. / 210.);
  if (wb < .98) {
    float v = dot(vP, B), vx = dot(dx, B), vy = dot(dy, B), w = 1. - wb;
    big += w * textureGrad(uMetal, vec2(u, v) * q1.xy + off, vec2(ux, vx) * q1.xy, vec2(uy, vy) * q1.xy);
    mid += w * textureGrad(uMetal, vec2(v, u) * q1.z + off.yx, vec2(vx, ux) * q1.z, vec2(vy, uy) * q1.z);
    sml += w * textureGrad(uMetal, vec2(u, v) * q2.xy + off * 3., vec2(ux, vx) * q2.xy, vec2(uy, vy) * q2.xy);
  }
  if (wb > .02) {
    float v = dot(vP, C), vx = dot(dx, C), vy = dot(dy, C);
    vec2 o2 = off + vec2(.41, .23);
    big += wb * textureGrad(uMetal, vec2(u, v) * q1.xy + o2, vec2(ux, vx) * q1.xy, vec2(uy, vy) * q1.xy);
    mid += wb * textureGrad(uMetal, vec2(v, u) * q1.z + o2.yx, vec2(vx, ux) * q1.z, vec2(vy, uy) * q1.z);
    sml += wb * textureGrad(uMetal, vec2(u, v) * q2.xy + o2 * 3., vec2(ux, vx) * q2.xy, vec2(uy, vy) * q2.xy);
  }
  float plain = uMode.w;
  float cloud = ((mid.r - .5) * 1.5 + (sml.r - .5) * .5) * (1. - plain), tone2 = (big.r - .5) * 2. * (1. - plain);
  float streak = ((big.g - .5) * .9 + (sml.g - .5) * .9) * (1. - plain * .75);
  float speck = max(sml.b * smoothstep(.35, .75, sml.r + mid.r * .4) * .9, mid.b * mid.b * .35) * (1. - plain);
  float scr = max(sml.a, big.a * .5) * (1. - plain);

  // how strongly the face is bent (1/mm): > 0 outer side of a bend, < 0 inner side
  vec3 nx = dFdx(vN), ny = dFdy(vN);
  float bent = (gl_FrontFacing ? 1. : -1.) * (dot(nx, dx) + dot(ny, dy)) / max(dot(dx, dx) + dot(dy, dy), 1e-9) * (1. - plain);

  float rough = f0.w;
  vec3 F0 = f0.rgb, body = kd.rgb;
  if (cut > .5) { // laser cut: fine grooves across the sheet, a thin burnt skin, brighter than the scale
    float g = (sml.g - .5) * 2., d = (sml.r - .5) * 2.;
    F0 = mix(vec3(.36, .35, .335), vec3(.23, .195, .16), clamp(.45 + d * .45 + g * .15, 0., 1.)) * (1. + g * .20);
    body = vec3(.030, .026, .022);
    rough = clamp(.40 + g * .06, .2, .8);
    N = normalize(N + (B * (1. - abs(dot(Ng, B))) + C * (1. - abs(dot(Ng, C)))) * g * .12 * calm);
  } else {
    F0 *= max(.2, 1. + cloud * how.y * .45 + streak * how.x * .42);
    F0 = mix(F0, F0 * vec3(1.13, 1.0, .84), clamp(tone2 * how.y * .9, 0., 1.)); // straw-brown and blue areas of the scale
    F0 = mix(F0, F0 * vec3(.88, 1.0, 1.10), clamp(-tone2 * how.y * .9, 0., 1.));
    body *= 1. + cloud * how.y * .6 + streak * how.x * .4;
    rough = clamp(rough - cloud * how.y * .10 + streak * how.x * .05, .06, 1.);
    // the outer side of a bend is stretched and rubbed: lighter and duller; dirt stays in the inner corner
    float outer = smoothstep(.05, .14, bent) * how.x, inner = smoothstep(.04, .14, -bent);
    F0 = mix(F0, vec3(.53, .53, .515) * (.7 + .6 * sml.g), outer * .85); rough = mix(rough, .47, outer);
    F0 *= 1. - inner * .35; rough += inner * .12;
    // press brake: rubbed up to the shoulder of the die, a line where that was
    if (plain < .5 && min(vFold.x, vFold.y) < uSheet.x + 4.) {
      float die = uSheet.x, to = abs(vFold.x - die) < abs(vFold.y - die) ? vFold.x : vFold.y;
      float wm = max(.55, px * .8), part = smoothstep(.30, .62, mid.g * .5 + big.r * .5);
      float mark = smoothstep(wm * 1.7, wm * .5, abs(to - die)) * min(1., .75 / wm) * (.35 + .65 * part);
      F0 *= (1. + .10 * smoothstep(die + 1., die - 1., to)) * (1. - .60 * mark); body *= 1. - .5 * mark;
      F0 += .05 * smoothstep(wm * 1.7, wm * .5, abs(to - die + 1.6)) * min(1., .6 / wm) * part;
    }
    if (uSheet.w > 0.) { // the edge of the coil has a thicker, bluer scale
      float in_ = uSheet.w - abs(vP.y - uMid.y) - cloud * 130. - 26.;
      float rim_ = smoothstep(58., -10., in_) * smoothstep(.75, .95, Ng.z);
      F0 *= mix(vec3(1.), vec3(.50, .74, .83), rim_ * .8); body *= 1. - rim_ * .3; rough += rim_ * .03;
    }
    // hands, oil and dust: areas with less gloss
    float dim = smoothstep(.02 - large * .25, .30 + large * .35, (mid.r - .5) + (sml.r - .5) * .8 - tone2 * .12) * how.y * (1. - plain);
    rough = min(rough + dim * .11, 1.); body += dim * .008;
    // paint and primer in a workshop: grime in the clouds, dust on what lies flat
    float dull = smoothstep(.12, .06, f0.g) * (1. - plain);
    body *= 1. - dull * clamp(.18 + cloud * .8 + tone2 * .35, 0., .6);
    body = mix(body, vec3(.20, .185, .165), dull * smoothstep(.55, .95, Ng.z) * clamp(.05 + (sml.r - .5) * .35 + (mid.r - .5) * .3, 0., .22));
    // specks of rust and dust, scratches down to the bright steel
    float sp = speck * how.z;
    F0 = mix(F0, vec3(.055, .045, .04), sp * .8); body = mix(body, vec3(.105, .062, .036), sp * .7); rough = mix(rough, .75, sp * .8);
    F0 = mix(F0, vec3(.52, .51, .49), scr * how.x * .30);
    // sheet is never quite flat, streaks break up the glare
    vec3 T = normalize(U - Ng * dot(U, Ng) + 1e-4), S = cross(Ng, T);
    vec2 lean = vec2((big.r - .5) * .040, (mid.r - .5) * .045 + streak * how.x * .034) * (1. - large * .82);
    if (uSheet.z > 0.) lean += waves(vec2(u, mix(dot(vP, B), dot(vP, C), step(.5, wb))) + off * 900.) * uSheet.z * (kd.w * 1.6 + .2);
    lean += vec2(sml.r - .5, sml.g - .5) * .045 * kd.w * (1. - large * .5);
    N += (T * lean.x + S * lean.y) * (1. - plain) * calm;
    N = normalize(N);
  }
  if (how.w > 1.5 && how.w < 2.5) { // checker plate: raised lentils, every other one turned
    vec3 flat_ = abs(Ng); // on the sides of a box as well as on its top
    bool lies = flat_.z > max(flat_.x, flat_.y), faces = flat_.y > flat_.x;
    vec3 P = lies || faces ? vec3(1., 0., 0.) : vec3(0., 1., 0.), Q = lies ? vec3(0., 1., 0.) : vec3(0., 0., 1.);
    float top = smoothstep(.8, .95, max(flat_.z, max(flat_.x, flat_.y)));
    vec2 g = vec2(dot(vP, P), dot(vP, Q)) / 30., c = floor(g), f = (g - c - .5) * 30.;
    float s = mod(c.x + c.y, 2.) < .5 ? 1. : -1.;
    vec2 e = vec2(f.x + s * f.y, f.y - s * f.x) * .7071;
    float r = length(vec2(e.x / 12., e.y / 3.9 * (1. + .35 * pow(abs(e.x) / 12., 2.))));
    float w = max(.18, px / 5.), on = smoothstep(1. + w, 1. - w, r) * top;
    vec2 n = vec2(e.x / 174., e.y / 21.) * smoothstep(1. + w, 1. - w * .5, r) * smoothstep(.45, .9, r) * 5.;
    n = vec2(n.x - s * n.y, n.y + s * n.x) * .7071;
    float far = 1. - smoothstep(3., 12., px);
    N = normalize(N + (P * n.x + Q * n.y) * top * far);
    F0 = mix(F0 * .84, max(F0 * 1.2, vec3(.44, .437, .425)), on); rough = mix(rough + .05, rough - .08, on);
  }
  if (how.w > 2.5 && how.w < 3.5) { // perforated sheet: round holes in a staggered row
    vec2 g = vec2(dot(vP, U), abs(dot(Ng, B)) > abs(dot(Ng, C)) ? dot(vP, C) : dot(vP, B)) / vec2(5.6, 4.85);
    g.x += .5 * mod(floor(g.y), 2.);
    vec2 f = (g - floor(g) - .5) * vec2(5.6, 4.85);
    float open = smoothstep(px * .7, -px * .7, length(f) - 1.75);
    open = mix(open, .35, smoothstep(1.6, 3.4, px)) * (1. - cut);
    if (open > .02 && open > hash1(gl_FragCoord.xy + uMode.y * 7.)) discard;
  }
  if (how.w > 4.5) { // rust: brown skin, orange bloom, the last of the dark scale
    float r = cloud * 1.1 + (sml.g - .5) * .7 + tone2 * .35;
    body = mix(vec3(.036, .022, .017), vec3(.120, .046, .021), smoothstep(-.35, .10, r));
    body = mix(body, vec3(.235, .100, .038), smoothstep(.05, .55, r + speck * .6) * .8);
    F0 = mix(vec3(.10, .095, .09), vec3(.035, .030, .027), smoothstep(-.45, -.1, r)); rough = mix(.55, .85, smoothstep(-.45, -.1, r));
  }
  if (how.w > 3.5 && how.w < 4.5) { // zinc: patches of crystals
    float z = cloud * 1.6 + (sml.b) * .6;
    F0 *= 1. + z * .35; F0 = mix(F0, F0 * vec3(1.05, 1.01, .84), clamp(tone2 * .7 + .2, 0., 1.));
  }
  // the outer edges are rubbed bright
  float rim = min(vRim.x, min(vRim.y, vRim.z));
  float wide = max(.55, px * .75);
  float worn = smoothstep(wide * 1.4, 0., rim) * min(1., .55 / wide) * (1. - plain) * step(how.w, 4.5);
  worn *= .55 + .9 * sml.r;
  worn *= mix(smoothstep(.62, .80, sml.r) * .5, 1., smoothstep(.10, .16, f0.g)); // paint is chipped, not rubbed
  F0 = mix(F0, vec3(.46, .45, .43), clamp(worn * .7, 0., .7)); rough = mix(rough, .36, worn * .6);

  // the light of the hall from every sampled direction, with the shadow the part throws on itself
  vec3 R = reflect(-V, N);
  float lobe = uMode.z;
  vec3 pos = vP + Ng * .15;
  float lit = 0., seen = 0., sum = 1e-4;
  for (int n = 0; n < uDirs.y; n += 1) {
    int i = (uDirs.x + n) % ${DIRS};
    vec4 d = uDir[i];
    float nl = dot(N, d.xyz), ng = dot(Ng, d.xyz);
    float way = exp(lobe * (dot(R, d.xyz) - 1.));
    float v = 0.;
    if (ng > 0.) {
      vec4 p = vec4(pos, 1.), A = uTA[i], B4 = uTB[i];
      vec2 t = vec2(dot(p, A), dot(p, B4));
      // how much the depth of this face changes over a pixel of the map: no shadow of the face on itself
      float slack = (abs(dot(Ng, A.xyz)) / dot(A.xyz, A.xyz) + abs(dot(Ng, B4.xyz)) / dot(B4.xyz, B4.xyz)) * .8 / (uTile.w * ng);
      t = (vec2(float(i % int(uTile.x)), floor(float(i) * uTile.y)) + clamp(t, 0., 1.)) * uTile.yz;
      v = texture(uDepths, vec3(t, .5 - (dot(pos - uMid.xyz, d.xyz) + min(slack, 14.)) * uMid.w));
    }
    lit += d.w * max(nl, 0.) * v;
    seen += way * v; sum += way;
  }
  lit *= ${DIRS}. / float(uDirs.y);
  float open = seen / sum;
  float under = floorLight(vP.xy + N.xy * max(vP.z, 4.) * .8);
  // light thrown back by the floor
  float bounce = (.5 - .5 * N.z) * under * .30;
  float light = lit + bounce;

  // mirror image: roof and walls where they are not hidden, else the steel beside; the floor below
  float a = rough * rough, s = a * 1.15 + .012;
  vec3 pm = vP * .001;
  vec3 up = normalize(vec3(R.xy, max(R.z, .02)));
  vec3 sky = mix(hall(pm, up, s), hall(pm, up, s * 2.6 + .05), .22 + .14 * large); // the wide foot of the glare
  vec3 self = (F0 * .80 + body) * (.03 + .80 * sqrt(light)); // steel of the part itself, lit about as this place
  sky = mix(self, sky, open);
  float reach = min(vP.z / max(-R.z, .04), 4000.);
  vec2 spot = vP.xy + R.xy * reach;
  float fl = floorLight(spot);
  vec3 ground = mix(self * .85 + uFloorColor * .02, uFloorColor, fl);
  vec3 mirror = mix(ground, sky, smoothstep(-.10 - s * .8, .10 + s * .8, R.z));

  // how much of the mirror image a rough surface shows (fit of the GGX integral)
  vec4 e = rough * vec4(-1., -.0275, -.572, .022) + vec4(1., .0425, 1.04, -.04);
  float a4 = min(e.x * e.x, exp2(-9.28 * nv)) * e.x + e.y;
  vec2 ab = vec2(-1.04, 1.04) * a4 + e.zw;
  vec3 color = body * light + mirror * (F0 * ab.x + ab.y * clamp(F0.g * 30., 0., 1.));
  if (how.w > .5 && how.w < 1.5) { // gloss of the paint over its colour, with the skin of an orange
    vec3 Nc = normalize(Ng + (U * (sml.r - .5) + cross(Ng, U) * (sml.g - .5)) * .012 * (1. - plain));
    vec3 Rc = reflect(-V, Nc);
    float fr = .04 + .96 * pow(1. - max(dot(Nc, V), 0.), 5.);
    vec3 top = mix(self, hall(pm, normalize(vec3(Rc.xy, max(Rc.z, .02))), .03), open);
    color += mix(ground, top, smoothstep(-.06, .06, Rc.z)) * fr;
  }
  if (uLine.a > 0.) { // technical look: the edges drawn
    float w = min(vRim.x / max(length(vec2(dFdx(vRim.x), dFdy(vRim.x))), 1e-6), min(vRim.y / max(length(vec2(dFdx(vRim.y), dFdy(vRim.y))), 1e-6),
      vRim.z / max(length(vec2(dFdx(vRim.z), dFdy(vRim.z))), 1e-6)));
    color = mix(color, uLine.rgb, (1. - smoothstep(.45, 1.35, w)) * uLine.a);
  }
  outColor = vec4(uMode.x > .5 ? picture(color, gl_FragCoord.xy) : color, 1.);
}
`;

// ---- the floor and the hall behind it ------------------------------------------------------------------------------------------
export const BACK_VERT = `${HEAD}
in vec3 position;
uniform vec4 uRight, uUp, uFwd;   // axes of the picture times its size; w = shift
out vec3 vRay;
out vec2 vUv;
void main() {
  vUv = position.xy * .5 + .5;
  vRay = uFwd.xyz + uRight.xyz * (position.x + uRight.w) + uUp.xyz * (position.y + uUp.w);
  gl_Position = vec4(position.xy, 1., 1.);
}
`;

export const BACK_FRAG = `${HEAD}
in vec3 vRay;
in vec2 vUv;
out vec4 outColor;
uniform vec3 uEye;
uniform vec4 uMode;
uniform sampler2D uFloor, uGrain, uShade;
uniform vec4 uArea;     // piece of floor of the big texture: middle, half size, size of a tile of the grain
uniform vec4 uBox;
uniform vec3 uPaper[3]; // technical look: colour at the top, at the bottom, of the shadow
${HALL}${PICTURE}
void main() {
  vec3 r = normalize(vRay);
  float shade = 1., edge = 1.;
  vec3 color;
  if (uMode.w > .5) { // technical look: paper with a soft shadow
    color = mix(uPaper[1], uPaper[0], smoothstep(0., 1., vUv.y));
    if (r.z < -.002 && uEye.z > 0.) {
      vec2 p = uEye.xy - r.xy * (uEye.z / r.z);
      vec2 t = (p - uBox.xy) / uBox.zw;
      vec2 s = texture(uShade, t * .5 + .5).xy;
      shade = mix(1., s.x / max(s.y, 1e-4), smoothstep(1., .7, max(abs(t.x), abs(t.y))) * smoothstep(-.02, -.18, r.z));
      color = mix(color, uPaper[2], (1. - shade) * .62);
    }
    outColor = vec4(uMode.x > .5 ? picture(color, gl_FragCoord.xy) : color, 1.);
    return;
  }
  vec3 e = uEye * .001;
  if (r.z < -.004) {
    float dist = -uEye.z / r.z;
    vec2 p = uEye.xy + r.xy * dist;
    vec2 t = (p - uArea.xy) / uArea.z;
    vec4 m = texture(uFloor, t * .5 + .5);
    vec4 g1 = texture(uGrain, p / uArea.w), g2 = texture(uGrain, mat2(.7986, .6018, -.6018, .7986) * p / (uArea.w * .61) + .3);
    float px = length(fwidth(p));
    float v = m.r * m.r;
    float grit = (g1.r + g2.r - 1.) * 1.35, fleck = (g1.g + g2.g - 1.) * 1.9, soft = .46 + smoothstep(1., 9., px) * .4;
    float near = smoothstep(.55, .16, px);
    if (near > 0.) { // close to the floor the flecks are heaps of sand and dust themselves
      vec4 g3 = texture(uGrain, mat2(.6, -.8, .8, .6) * p / (uArea.w * .19) + .7);
      grit += (g3.r - .5) * 1.5 * near - grit * .25 * near;
      fleck = mix(fleck, fleck * .75 + (g3.g - .5) * 1.7, near); soft += .22 * near;
      g2.b = max(g2.b, g3.b * near * .7);
    }
    float bare = smoothstep(-soft, soft, (m.g * 2. - 1.) * 1.05 + fleck);
    v *= 1. + grit * .42;
    v += bare * (.092 + fleck * .09) + (g1.b * .10 + g2.b * .07) * (.3 + .7 * bare) - (g1.a + g2.a) * v * .20;
    vec3 base = v * mix(mix(vec3(.965, 1.015, .935), vec3(1.10, .985, .945), m.a), vec3(1.13, .995, .860), bare * .75);
    vec2 b = (p - uBox.xy) / uBox.zw;
    vec2 s = texture(uShade, b * .5 + .5).xy;
    shade = mix(1., s.x / max(s.y, 1e-4), smoothstep(1., .88, max(abs(b.x), abs(b.y))));
    // hidden light is replaced a little by light from the steel and the floor beside; the doors light one side more
    vec3 light = vec3(shade) + (1. - shade) * vec3(.045, .042, .040);
    light *= 1.02 - .36 * tanh(dot(p - uArea.xy, vec2(uTurn.y * .97 + uTurn.x * .24, uTurn.x * .97 - uTurn.y * .24)) / uArea.z * 1.5);
    vec3 R = vec3(r.xy, -r.z);
    float rough = .62 - .20 * m.b + bare * .08 + grit * .05;
    float nv = -r.z;
    float fr = .035 + (1. - rough) * pow(1. - nv, 5.) * .9;
    vec3 mirror = hall(p.xyx * vec3(.001, .001, 0.), R, rough * rough * 1.1) * mix(.25, 1., shade * shade);
    color = base * light + mirror * fr;
    float gone = smoothstep(7000., 13500., dist);
    if (gone > 0.) color = mix(color, hall(e, normalize(vec3(r.xy, .001)), .05) * .8, gone * gone);
  } else {
    color = hall(e, normalize(vec3(r.xy, max(r.z, .001))), .05) * .8;
  }
  outColor = vec4(uMode.x > .5 ? picture(color, gl_FragCoord.xy) : color, 1.);
}
`;

// ---- adding frames up and showing the sum ----------------------------------------------------------------------------------------
export const COPY_FRAG = `${HEAD}
in vec2 vUv;
out vec4 outColor;
uniform sampler2D uFrame;
void main() { outColor = vec4(min(texelFetch(uFrame, ivec2(gl_FragCoord.xy), 0).rgb, 24.), 1.); }
`;

export const SHOW_FRAG = `${HEAD}
in vec2 vUv;
out vec4 outColor;
uniform sampler2D uSum;
uniform float uSharp;
${PICTURE}
vec3 at(ivec2 p) {
  vec4 c = texelFetch(uSum, clamp(p, ivec2(0), ivec2(uSize.xy) - 1), 0);
  return c.rgb / max(c.a, 1.);
}
void main() {
  ivec2 p = ivec2(gl_FragCoord.xy);
  vec3 c = at(p);
  if (uSharp > 0.) { // the light sharpening every phone does
    vec3 n = (at(p + ivec2(1, 0)) + at(p - ivec2(1, 0)) + at(p + ivec2(0, 1)) + at(p - ivec2(0, 1))) * .25;
    vec3 d = c - n;
    c = max(c + clamp(d * uSharp, -.10 * c - .01, .10 * c + .01), 0.);
  }
  outColor = vec4(picture(c, gl_FragCoord.xy), 1.);
}
`;
