import * as T from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import type { PoseOut } from '../core/engine';
import { XP_MODEL } from './xpModel';

export type Quality = 'high' | 'medium' | 'low';
// Legacy decimated tiers (default). The XP-rig export (tools/jinx-rig-audit) is a
// single full-res tier, opt-in via ?xp URL param or VITE_XP_MODEL=1; the file must
// exist at models/jinx-xp-full.glb (Stage3D falls back to LEGACY_MODEL on load error).
export const LEGACY_MODEL: Record<Quality, string> = { high: 'models/jinx-full.glb', medium: 'models/jinx-medium.glb', low: 'models/jinx-low.glb' };
// XP_MODEL (opt-in XP rig flag) is defined in ./xpModel, shared with the UI.
export const MODEL: Record<Quality, string> = XP_MODEL
  ? { high: 'models/jinx-xp-full.glb', medium: 'models/jinx-xp-full.glb', low: 'models/jinx-xp-full.glb' }
  : LEGACY_MODEL;
const REQUIRED_BONES = ['root', 'pelvis', 'spine', 'chest', 'neck', 'head', 'upperarm_R', 'upperarm_L', 'forearm_R', 'forearm_L', 'wrist_R', 'wrist_L', 'thigh_R', 'thigh_L', 'shin_R', 'shin_L', 'ankle_R', 'ankle_L', 'eye_R', 'eye_L', 'braid_R_01', 'braid_L_01'];
const REQUIRED_MORPHS = ['jawOpen', 'eyeBlinkL', 'eyeBlinkR', 'mouthSmileL', 'mouthFunnel', 'mouthPucker', 'mouthRollLower', 'browInnerUp'];
// Legacy skeleton rest frames (parent + world quaternion per joint), extracted from
// jinx-full.glb. World quats are identity (game-export convention), so engine
// joint quaternions are world-aligned rotations of the legacy bind pose; apply()
// retargets them onto any model's own rest frames via per-bone deltas.
const LEGACY_PARENT: Record<string, string | null> = {
  ankle_L: 'shin_L', ankle_R: 'shin_R', boot_toe_L: 'ankle_L',
  boot_toe_R: 'ankle_R', braid_L_01: 'head', braid_L_02: 'braid_L_01',
  braid_L_03: 'braid_L_02', braid_L_04: 'braid_L_03', braid_L_05: 'braid_L_04',
  braid_L_06: 'braid_L_05', braid_L_07: 'braid_L_06', braid_L_08: 'braid_L_07',
  braid_L_09: 'braid_L_08', braid_L_10: 'braid_L_09', braid_L_11: 'braid_L_10',
  braid_L_12: 'braid_L_11', braid_R_01: 'head', braid_R_02: 'braid_R_01',
  braid_R_03: 'braid_R_02', braid_R_04: 'braid_R_03', braid_R_05: 'braid_R_04',
  braid_R_06: 'braid_R_05', braid_R_07: 'braid_R_06', braid_R_08: 'braid_R_07',
  braid_R_09: 'braid_R_08', braid_R_10: 'braid_R_09', braid_R_11: 'braid_R_10',
  braid_R_12: 'braid_R_11', chest: 'spine', eye_L: 'head',
  eye_R: 'head', finger_L_1_1: 'wrist_L', finger_L_1_2: 'finger_L_1_1',
  finger_L_1_3: 'finger_L_1_2', finger_L_2_1: 'wrist_L', finger_L_2_2: 'finger_L_2_1',
  finger_L_2_3: 'finger_L_2_2', finger_L_3_1: 'wrist_L', finger_L_3_2: 'finger_L_3_1',
  finger_L_3_3: 'finger_L_3_2', finger_L_4_1: 'wrist_L', finger_L_4_2: 'finger_L_4_1',
  finger_L_4_3: 'finger_L_4_2', finger_L_5_1: 'wrist_L', finger_L_5_2: 'finger_L_5_1',
  finger_L_5_3: 'finger_L_5_2', finger_R_1_1: 'wrist_R', finger_R_1_2: 'finger_R_1_1',
  finger_R_1_3: 'finger_R_1_2', finger_R_2_1: 'wrist_R', finger_R_2_2: 'finger_R_2_1',
  finger_R_2_3: 'finger_R_2_2', finger_R_3_1: 'wrist_R', finger_R_3_2: 'finger_R_3_1',
  finger_R_3_3: 'finger_R_3_2', finger_R_4_1: 'wrist_R', finger_R_4_2: 'finger_R_4_1',
  finger_R_4_3: 'finger_R_4_2', finger_R_5_1: 'wrist_R', finger_R_5_2: 'finger_R_5_1',
  finger_R_5_3: 'finger_R_5_2', forearm_L: 'upperarm_L', forearm_R: 'upperarm_R',
  fringe_1: 'head', fringe_2: 'fringe_1', fringe_3: 'fringe_2',
  head: 'neck', neck: 'chest', pelvis: 'root',
  root: null, shin_L: 'thigh_L', shin_R: 'thigh_R',
  shoulder_L: 'chest', shoulder_R: 'chest', spine: 'pelvis',
  thigh_L: 'pelvis', thigh_R: 'pelvis', upperarm_L: 'shoulder_L',
  upperarm_R: 'shoulder_R', wrist_L: 'forearm_L', wrist_R: 'forearm_R',
};
const LEGACY_REST_Q: Record<string, [number, number, number, number]> = {
  ankle_L: [0.0000,0.0000,0.0000,1.0000], ankle_R: [0.0000,0.0000,0.0000,1.0000], boot_toe_L: [0.0000,0.0000,0.0000,1.0000],
  boot_toe_R: [0.0000,0.0000,0.0000,1.0000], braid_L_01: [0.0000,0.0000,0.0000,1.0000], braid_L_02: [0.0000,0.0000,0.0000,1.0000],
  braid_L_03: [0.0000,0.0000,0.0000,1.0000], braid_L_04: [0.0000,0.0000,0.0000,1.0000], braid_L_05: [0.0000,0.0000,0.0000,1.0000],
  braid_L_06: [0.0000,0.0000,0.0000,1.0000], braid_L_07: [0.0000,0.0000,0.0000,1.0000], braid_L_08: [0.0000,0.0000,0.0000,1.0000],
  braid_L_09: [0.0000,0.0000,0.0000,1.0000], braid_L_10: [0.0000,0.0000,0.0000,1.0000], braid_L_11: [0.0000,0.0000,0.0000,1.0000],
  braid_L_12: [0.0000,0.0000,0.0000,1.0000], braid_R_01: [0.0000,0.0000,0.0000,1.0000], braid_R_02: [0.0000,0.0000,0.0000,1.0000],
  braid_R_03: [0.0000,0.0000,0.0000,1.0000], braid_R_04: [0.0000,0.0000,0.0000,1.0000], braid_R_05: [0.0000,0.0000,0.0000,1.0000],
  braid_R_06: [0.0000,0.0000,0.0000,1.0000], braid_R_07: [0.0000,0.0000,0.0000,1.0000], braid_R_08: [0.0000,0.0000,0.0000,1.0000],
  braid_R_09: [0.0000,0.0000,0.0000,1.0000], braid_R_10: [0.0000,0.0000,0.0000,1.0000], braid_R_11: [0.0000,0.0000,0.0000,1.0000],
  braid_R_12: [0.0000,0.0000,0.0000,1.0000], chest: [0.0000,0.0000,0.0000,1.0000], eye_L: [0.0000,0.0000,0.0000,1.0000],
  eye_R: [0.0000,0.0000,0.0000,1.0000], finger_L_1_1: [0.0000,0.0000,0.0000,1.0000], finger_L_1_2: [0.0000,0.0000,0.0000,1.0000],
  finger_L_1_3: [0.0000,0.0000,0.0000,1.0000], finger_L_2_1: [0.0000,0.0000,0.0000,1.0000], finger_L_2_2: [0.0000,0.0000,0.0000,1.0000],
  finger_L_2_3: [0.0000,0.0000,0.0000,1.0000], finger_L_3_1: [0.0000,0.0000,0.0000,1.0000], finger_L_3_2: [0.0000,0.0000,0.0000,1.0000],
  finger_L_3_3: [0.0000,0.0000,0.0000,1.0000], finger_L_4_1: [0.0000,0.0000,0.0000,1.0000], finger_L_4_2: [0.0000,0.0000,0.0000,1.0000],
  finger_L_4_3: [0.0000,0.0000,0.0000,1.0000], finger_L_5_1: [0.0000,0.0000,0.0000,1.0000], finger_L_5_2: [0.0000,0.0000,0.0000,1.0000],
  finger_L_5_3: [0.0000,0.0000,0.0000,1.0000], finger_R_1_1: [0.0000,0.0000,0.0000,1.0000], finger_R_1_2: [0.0000,0.0000,0.0000,1.0000],
  finger_R_1_3: [0.0000,0.0000,0.0000,1.0000], finger_R_2_1: [0.0000,0.0000,0.0000,1.0000], finger_R_2_2: [0.0000,0.0000,0.0000,1.0000],
  finger_R_2_3: [0.0000,0.0000,0.0000,1.0000], finger_R_3_1: [0.0000,0.0000,0.0000,1.0000], finger_R_3_2: [0.0000,0.0000,0.0000,1.0000],
  finger_R_3_3: [0.0000,0.0000,0.0000,1.0000], finger_R_4_1: [0.0000,0.0000,0.0000,1.0000], finger_R_4_2: [0.0000,0.0000,0.0000,1.0000],
  finger_R_4_3: [0.0000,0.0000,0.0000,1.0000], finger_R_5_1: [0.0000,0.0000,0.0000,1.0000], finger_R_5_2: [0.0000,0.0000,0.0000,1.0000],
  finger_R_5_3: [0.0000,0.0000,0.0000,1.0000], forearm_L: [0.0000,0.0000,0.0000,1.0000], forearm_R: [0.0000,0.0000,0.0000,1.0000],
  fringe_1: [0.0000,0.0000,0.0000,1.0000], fringe_2: [0.0000,0.0000,0.0000,1.0000], fringe_3: [0.0000,0.0000,0.0000,1.0000],
  head: [0.0000,0.0000,0.0000,1.0000], neck: [0.0000,0.0000,0.0000,1.0000], pelvis: [0.0000,0.0000,0.0000,1.0000],
  root: [0.0000,0.0000,0.0000,1.0000], shin_L: [0.0000,0.0000,0.0000,1.0000], shin_R: [0.0000,0.0000,0.0000,1.0000],
  shoulder_L: [0.0000,0.0000,0.0000,1.0000], shoulder_R: [0.0000,0.0000,0.0000,1.0000], spine: [0.0000,0.0000,0.0000,1.0000],
  thigh_L: [0.0000,0.0000,0.0000,1.0000], thigh_R: [0.0000,0.0000,0.0000,1.0000], upperarm_L: [0.0000,0.0000,0.0000,1.0000],
  upperarm_R: [0.0000,0.0000,0.0000,1.0000], wrist_L: [0.0000,0.0000,0.0000,1.0000], wrist_R: [0.0000,0.0000,0.0000,1.0000],
};
const LEGACY_HEIGHT = 1.3452; // eye-to-ankle span of jinx-full.glb at rest (m): eyes y=1.4867, ankles y=0.1415
const LEGACY_PELVIS_Y = .9092; // legacy pelvis world height at rest (m); engine pelvis offsets are relative to this
const LEGACY_LEG = .7345; // legacy thigh->ankle length at rest (m): 0.4139 + 0.3207 from jinx-full.glb joints
// Parents-first order of the legacy joints, and each joint's rest LOCAL quaternion
// (world parent inverse * world), for FK of the engine pose over the legacy hierarchy.
const LEGACY_ORDER: string[] = (() => {
  const out: string[] = [], seen = new Set<string>();
  for (let guard = 0; out.length < Object.keys(LEGACY_PARENT).length && guard++ < 1000;)
    for (const n in LEGACY_PARENT) { const p = LEGACY_PARENT[n] ?? null; if (!seen.has(n) && (p === null || !(p in LEGACY_PARENT) || seen.has(p))) { seen.add(n); out.push(n); } }
  return out;
})();
const LEGACY_LOCAL = new Map<string, T.Quaternion>(LEGACY_ORDER.map(n => {
  const p = LEGACY_PARENT[n]!, w = new T.Quaternion().fromArray(LEGACY_REST_Q[n]!);
  return [n, p && LEGACY_REST_Q[p] ? new T.Quaternion().fromArray(LEGACY_REST_Q[p]!).invert().multiply(w) : w] as const;
}));
// Spine-chain joints whose engine bend is damped on the XP rig (see spineF): the engine's
// bend amplitudes assume the legacy spine segment lengths and pinch the XP waist.
const SPINE_DAMP = new Set(['pelvis', 'spine', 'chest']);
const STEP = 1 / 120, V = () => new T.Vector3(), Qn = () => new T.Quaternion();
const UP = new T.Vector3(0, 1, 0);

interface Chain { bones: T.Bone[]; rest: T.Vector3[]; len: number[]; dir: T.Vector3[]; p: T.Vector3[]; o: T.Vector3[] }
interface Ball { bone: T.Bone; off: T.Vector3; r: number; at: T.Vector3 }

export class AvatarRig {
  readonly group = new T.Group();
  readonly bones = new Map<string, T.Bone>();
  private morphed: T.Mesh[] = []; private chains: Chain[] = []; private balls: Ball[] = []; private acc = 0; private pelvisRest = V();
  private fringe: T.Bone[] = []; private lastHead = Qn(); private fr = { x: 0, z: 0, vx: 0, vz: 0 };
  private t1 = V(); private t2 = V(); private q1 = Qn(); private q2 = Qn(); private q3 = Qn(); private hit = V();
  // Retargeting state: this model's rest world quaternions (+ inverses), per-bone delta
  // inv(legacyRestWorld) * modelRestWorld, mapped bones in hierarchy-depth order, and
  // scratch legacy-pose world quaternions reused every apply().
  private restQ = new Map<string, T.Quaternion>(); private restQInv = new Map<string, T.Quaternion>();
  private deltaQ = new Map<string, T.Quaternion>(); private driven: T.Bone[] = [];
  private legW = new Map<string, T.Quaternion>(); private headOff = new T.Vector3(0, .08, .05);
  private pelvisY0 = LEGACY_PELVIS_Y; private groupScale = 1; private pdir = V();
  private spineF = 1; // XP spine-bend damp factor (1 = engine as-is); see constructor
  /** Height of the furniture under a point, or -1 when there is none. Set by the scene; braids rest on it. */
  surface: ((x: number, z: number) => number) | null = null; frontEdge = -.16;
  /** Turntable yaw (radians) premultiplied over the engine root rotation; driven by the cursor in Stage3D. */
  turn = 0;
  /** This model's scaled leg length relative to legacy (1 on legacy tiers). Stage3D scales
   *  the walk floorSpeed by it so stride/floor stay in sync on the XP rig's proportions. */
  legRatio = 1;
  private constructor(readonly scene: T.Object3D) {
    this.group.add(scene);
    scene.traverse(o => {
      if ((o as T.Bone).isBone) this.bones.set(o.name, o as T.Bone);
      const m = o as T.Mesh; if (m.isMesh) { m.frustumCulled = false; m.castShadow = true; m.receiveShadow = !/face|eyeball|hair|teeth|cavity/.test(m.name); if (m.morphTargetDictionary) this.morphed.push(m); }
    });
    // 'face' lookup: GLTFLoader names primitive children from the glTF mesh name and
    // reserves the node name first, so a multi-primitive face mesh arrives as
    // face_1/face_2 (single-primitive legacy models arrive as exactly 'face').
    const face = this.morphed.find(m => m.name === 'face')
      ?? this.morphed.find(m => /^face(_\d+)?$/.test(m.name))
      ?? this.morphed.find(m => REQUIRED_MORPHS.every(n => m.morphTargetDictionary?.[n] !== undefined));
    const missing = REQUIRED_BONES.filter(b => !this.bones.has(b)), mm = REQUIRED_MORPHS.filter(n => face?.morphTargetDictionary?.[n] === undefined);
    if (missing.length || mm.length) throw new Error(`Character file is incomplete: ${[...missing, ...mm].join(', ')}`);
    // Rest frames of THIS model (before any pose): per-bone delta vs legacy rest, plus a
    // group scale normalising the eye-to-ankle height span to the legacy skeleton
    // (engine offsets and camera framing are tuned in legacy metres; a rig authored at
    // a different overall scale would otherwise be mis-framed and mis-proportioned).
    // Legacy tiers measure span == LEGACY_HEIGHT, so their scale stays 1.
    this.group.updateMatrixWorld(true);
    for (const [n, b] of this.bones) {
      const q = b.getWorldQuaternion(new T.Quaternion()); this.restQ.set(n, q); this.restQInv.set(n, q.clone().invert());
      const lq = LEGACY_REST_Q[n]; if (lq) this.deltaQ.set(n, new T.Quaternion().fromArray(lq).invert().multiply(q));
    }
    for (const n of LEGACY_ORDER) this.legW.set(n, new T.Quaternion().fromArray(LEGACY_REST_Q[n]!));
    const depthOf = (b: T.Bone) => { let d = 0; for (let o: T.Object3D | null = b; o?.parent; o = o.parent) d++; return d; };
    this.driven = [...this.bones.values()].filter(b => this.deltaQ.has(b.name)).sort((a, b) => depthOf(a) - depthOf(b));
    // Span over anatomical landmarks present in both rigs (eye/head top, ankle bottom).
    // The required-bone min/max is NOT comparable: the legacy root sits at the floor
    // (y=0) but the XP 'root' (DEF-spine) sits at pelvis height, which alone could
    // drive the scale to a clamped 0.6 or 1.6. ?noscale bypasses scaling for A/B tests.
    const landmark = (names: string[]) => names.map(n => [n, this.bones.get(n)?.getWorldPosition(V()).y] as const).filter((e): e is readonly [string, number] => e[1] !== undefined);
    const tops = landmark(['eye_L', 'eye_R', 'head']), bots = landmark(['ankle_L', 'ankle_R']);
    if (tops.length && bots.length) {
      const top = tops.reduce((a, b) => b[1] > a[1] ? b : a), bot = bots.reduce((a, b) => b[1] < a[1] ? b : a);
      const span = top[1] - bot[1];
      let noScale = false; try { noScale = new URLSearchParams(location.search).has('noscale'); } catch { /* tests */ }
      const s = noScale || span <= 0 ? 1 : T.MathUtils.clamp(LEGACY_HEIGHT / span, .6, 1.6);
      this.groupScale = s;
      this.pelvisY0 = this.bones.get('pelvis')?.getWorldPosition(V()).y ?? LEGACY_PELVIS_Y; // pre-scale world height (group scale still 1 here)
      const legOf = (sd: string) => { const a = this.bones.get(`thigh_${sd}`)?.getWorldPosition(V()), b = this.bones.get(`shin_${sd}`)?.getWorldPosition(V()), c = this.bones.get(`ankle_${sd}`)?.getWorldPosition(V()); return a && b && c ? a.distanceTo(b) + b.distanceTo(c) : null; };
      const legs = [legOf('L'), legOf('R')].filter((v): v is number => v !== null);
      if (legs.length) this.legRatio = (legs.reduce((x, y) => x + y, 0) / legs.length) * s / LEGACY_LEG;
      this.group.scale.setScalar(s);
      console.info(`[edna] model eye-ankle span ${span.toFixed(3)}m (${bot[0]} ${bot[1].toFixed(2)} … ${top[0]} ${top[1].toFixed(2)}; legacy ${LEGACY_HEIGHT}m) — group scale ${s.toFixed(3)}${noScale ? ' (noscale)' : ''}`);
    }
    const headInv = this.restQInv.get('head'); if (headInv) this.headOff.applyQuaternion(headInv);
    // Spine damp: ?spine=<0..1> overrides; XP rigs default to 0.75, legacy tiers stay 1.
    let spineParam: number | null = null;
    try { const v = new URLSearchParams(location.search).get('spine'); if (v !== null) spineParam = parseFloat(v); } catch { /* tests */ }
    this.spineF = spineParam !== null && Number.isFinite(spineParam) ? T.MathUtils.clamp(spineParam, 0, 1) : XP_MODEL ? .75 : 1;
    if (this.spineF !== 1) console.info(`[edna] XP spine bend factor ${this.spineF} (?spine=0..1 to override)`);
    this.pelvisRest.copy(this.bones.get('pelvis')!.position); this.group.updateMatrixWorld(true);
    for (const s of ['R', 'L']) {
      // Discover the chain (sorted by numeric suffix) instead of assuming 12
      // segments: legacy models carry braid_<s>_01..12, the XP rig 01..09.
      const bones = [...this.bones.values()]
        .filter(b => new RegExp(`^braid_${s}_\\d+$`).test(b.name))
        .sort((a, b) => parseInt(a.name.slice(-2), 10) - parseInt(b.name.slice(-2), 10));
      const rest = bones.map(b => b.getWorldPosition(V())), last = rest.length - 1;
      const end = rest[last]!.clone().multiplyScalar(2).sub(rest[last - 1]!); rest.push(end); const dir = bones.map((_, i) => rest[i + 1]!.clone().sub(rest[i]!));
      this.chains.push({ bones, rest, len: dir.map(d => d.length()), dir: dir.map(d => d.normalize()), p: rest.map(r => r.clone()), o: rest.map(r => r.clone()) });
    }
    // Ball offsets are authored in legacy bone-local space (legacy rest frames are
    // world-aligned); convert into this model's bone-local frame via inverse rest world.
    const ball = (b: string, x: number, y: number, z: number, r: number) => {
      const off = new T.Vector3(x, y, z), inv = this.restQInv.get(b); if (inv) off.applyQuaternion(inv);
      this.balls.push({ bone: this.bones.get(b)!, off, r, at: V() });
    };
    ball('chest', 0, .06, .01, .115); ball('chest', .07, .12, 0, .085); ball('chest', -.07, .12, 0, .085); ball('spine', 0, .03, .02, .105); ball('pelvis', .06, -.02, 0, .115); ball('pelvis', -.06, -.02, 0, .115); ball('pelvis', 0, -.02, .1, .1); ball('neck', 0, .02, 0, .062); // front-centre pelvis ball: swinging braids/cloth drape over the thighs when seated, not down the lap centre
    for (const s of ['R', 'L']) { const k = s === 'R' ? -1 : 1; ball(`upperarm_${s}`, k * .02, -.08, 0, .05); ball(`forearm_${s}`, 0, -.02, 0, .045); ball(`thigh_${s}`, k * .01, -.14, 0, .085); ball(`thigh_${s}`, k * .02, -.32, 0, .07); }
    this.fringe = ['fringe_1', 'fringe_2', 'fringe_3'].map(n => this.bones.get(n)!).filter(Boolean);
  }
  static async load(url: string, onProgress?: (f: number) => void): Promise<AvatarRig> {
    const g = await new GLTFLoader().loadAsync(url, e => { if (e.total) onProgress?.(e.loaded / e.total); });
    return new AvatarRig(g.scene);
  }
  apply(p: PoseOut) {
    this.group.position.fromArray(p.rootPos); this.group.quaternion.fromArray(p.rootQ);
    if (this.turn) { this.q1.setFromAxisAngle(UP, this.turn); this.group.quaternion.premultiply(this.q1); }
    const pelvisBone = this.bones.get('pelvis')!;
    pelvisBone.position.copy(this.pelvisRest).add(this.t1.fromArray(p.pelvis));
    // Engine pelvis offsets are relative to LEGACY_PELVIS_Y: re-derive local Y so the
    // WORLD pelvis height hits the legacy target on any rig/scale (exact identity when
    // legacy: pelvisY0 == LEGACY_PELVIS_Y and groupScale == 1). Fixes bench/bed contact.
    pelvisBone.position.y += ((LEGACY_PELVIS_Y + p.pelvis[1]!) - this.groupScale * this.pelvisY0) / this.groupScale - p.pelvis[1]!;
    // Retarget engine quaternions (authored for the legacy skeleton, whose rest frames
    // are world-aligned) onto this model's rest frames: FK the pose over the legacy
    // hierarchy (rest locals where undriven) to legacy world orientations, then place
    // each mapped bone at legacyWorld * delta in world space, parents first so the
    // parent's world quaternion already reflects this frame's pose. Identity-delta
    // models (legacy tiers) reduce exactly to the previous direct-apply behaviour.
    for (const n of LEGACY_ORDER) {
      const par = LEGACY_PARENT[n], w = this.legW.get(n)!;
      if (par && this.legW.has(par)) w.copy(this.legW.get(par)!); else if (par && LEGACY_REST_Q[par]) w.fromArray(LEGACY_REST_Q[par]); else w.identity();
      const dq = p.joints.get(n);
      if (dq) { const local = this.q1.fromArray(dq); if (this.spineF < 1 && SPINE_DAMP.has(n)) local.slerp(LEGACY_LOCAL.get(n)!, 1 - this.spineF); w.multiply(local); }
      else w.multiply(LEGACY_LOCAL.get(n)!);
    }
    for (const b of this.driven) {
      const pw = b.parent ? b.parent.getWorldQuaternion(this.q1) : this.q1.identity();
      b.quaternion.copy(pw).invert().multiply(this.q2.copy(this.legW.get(b.name)!).multiply(this.deltaQ.get(b.name)!));
    }
    // Engine-driven names with no legacy rest frame (custom joints): apply directly.
    p.joints.forEach((q, n) => { if (!LEGACY_REST_Q[n]) this.bones.get(n)?.quaternion.fromArray(q); });
    for (const m of this.morphed) { const d = m.morphTargetDictionary!, w = m.morphTargetInfluences!; for (const n in d) w[d[n]!] = p.morphs[n] ?? 0; }
  }
  /** Braids: position-based chain at a fixed step, so motion is the same at any frame rate. */
  physics(dt: number, enabled = true) {
    this.group.updateMatrixWorld(true); const head = this.bones.get('head')!, hq = head.getWorldQuaternion(this.q1).clone();
    // Head rotation relative to this model's rest head frame (identity on legacy tiers,
    // where the world quaternion could be used directly as the delta).
    const hqRel = hq.clone().multiply(this.restQInv.get('head')!);
    for (const b of this.balls) b.bone.localToWorld(b.at.copy(b.off));
    this.acc = Math.min(this.acc + dt, .1); let n = 0; while (this.acc >= STEP) { this.acc -= STEP; n++; }
    for (const c of this.chains) {
      const anchor = c.bones[0]!.getWorldPosition(V());
      if (c.p[0]!.distanceTo(anchor) > .6) this.resetChain(c, anchor, hq);
      const a0 = c.p[0]!.clone();
      for (let k = 1; k <= n; k++) {
        c.p[0]!.lerpVectors(a0, anchor, k / n);
        for (let i = 1; i < c.p.length; i++) {
          const p = c.p[i]!, o = c.o[i]!; this.t1.copy(p).sub(o).multiplyScalar(.978); o.copy(p); p.add(this.t1); p.y -= 9.8 * STEP * STEP;
          if (i < 4) { this.t2.copy(c.dir[i - 1]!).applyQuaternion(hq).multiplyScalar(c.len[i - 1]!).add(c.p[i - 1]!); p.lerp(this.t2, [.10, .03, .01][i - 1]!); }
        }
        for (let it = 0; it < 3; it++) {
          for (let i = 1; i < c.p.length; i++) { const a = c.p[i - 1]!, p = c.p[i]!; this.t1.copy(p).sub(a); const l = this.t1.length() || 1e-6; this.t1.multiplyScalar((l - c.len[i - 1]!) / l); if (i === 1) p.sub(this.t1); else { p.addScaledVector(this.t1, -.6); a.addScaledVector(this.t1, .4); } }
          for (let i = 2; i < c.p.length; i++) { const p = c.p[i]!; for (const b of this.balls) { this.t1.copy(p).sub(b.at); const l = this.t1.length(), r = b.r + .022; if (l < r && l > 1e-5) this.push(p, c.o[i]!, this.hit.copy(this.t1).multiplyScalar((r - l) / l)); }
            if (p.y < .03) this.push(p, c.o[i]!, this.hit.set(0, .03 - p.y, 0));
            if (this.surface && p.z < this.frontEdge + .02) { const top = this.surface(p.x, p.z) + .024, up = top - p.y, fwd = this.frontEdge + .02 - p.z; if (up > 0 && top > .03) this.push(p, c.o[i]!, up < .14 || fwd > .1 ? this.hit.set(0, up, 0) : this.hit.set(0, 0, fwd)); } }
        }
      }
      if (!enabled) this.resetChain(c, anchor, hq);
      const parentQ = this.q3.copy(hq);
      // Parallel transport along the chain: segment 0 anchors to the head-rest frame,
      // later segments rotate by the direction change only — no independent per-segment
      // twist (which corkscrewed XP braids into flat ribbons in lying/sitting poses).
      let prevDir: T.Vector3 | null = null;
      c.bones.forEach((b, i) => {
        this.t1.copy(c.p[i + 1]!).sub(c.p[i]!).normalize();
        const w = prevDir ? this.q2.setFromUnitVectors(prevDir, this.t1).multiply(parentQ)
          : this.q2.setFromUnitVectors(this.t2.copy(c.dir[i]!).applyQuaternion(hqRel), this.t1).multiply(hqRel).multiply(this.restQ.get(b.name)!);
        b.quaternion.copy(parentQ).invert().multiply(w); parentQ.copy(w); prevDir = (prevDir ?? this.pdir).copy(this.t1);
      });
    }
    if (this.fringe.length && dt > 0) {
      const d = this.lastHead.clone().invert().multiply(hq), s = this.fr, k = Math.min(dt, .033); this.lastHead.copy(hq); const ax = d.x * 2 / k, az = d.z * 2 / k + d.y * 1.2 / k;
      s.vx += (-s.x * 90 - s.vx * 9 - ax * 2.2) * k; s.vz += (-s.z * 90 - s.vz * 9 - az * 2.2) * k; s.x = T.MathUtils.clamp(s.x + s.vx * k, -.16, .16); s.z = T.MathUtils.clamp(s.z + s.vz * k, -.2, .2);
      this.fringe.forEach((b, i) => b.rotation.set(Math.max(-.06, s.x) * (.3 + i * .35), 0, s.z * (.3 + i * .35)));
    }
  }
  /** Moves a braid point out of a solid without turning the correction into speed, and lets it drag on contact. */
  private push(p: T.Vector3, o: T.Vector3, d: T.Vector3) { p.add(d); o.add(d).lerp(p, .06); }
  private resetChain(c: Chain, anchor: T.Vector3, _hq: T.Quaternion) { c.p[0]!.copy(anchor); for (let i = 1; i < c.p.length; i++) { c.p[i]!.copy(c.p[i - 1]!).addScaledVector(this.t1.set(0, -1, -.12).normalize(), c.len[i - 1]!); } c.p.forEach((p, i) => c.o[i]!.copy(p)); }
  headWorld(out: T.Vector3) { return this.bones.get('head')!.localToWorld(out.copy(this.headOff)); }
  stats() { let tris = 0; this.scene.traverse(o => { const m = o as T.Mesh; if (m.isMesh) tris += (m.geometry.index?.count ?? 0) / 3; }); return { triangles: tris, bones: this.bones.size }; }
  dispose() {
    this.scene.traverse(o => { const m = o as T.Mesh; if (!m.isMesh) return; m.geometry.dispose(); (m as T.SkinnedMesh).skeleton?.dispose(); for (const x of ([] as T.Material[]).concat(m.material)) { for (const v of Object.values(x)) if (v instanceof T.Texture) v.dispose(); x.dispose(); } });
    this.group.removeFromParent();
  }
}
