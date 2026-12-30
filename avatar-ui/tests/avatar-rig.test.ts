import * as T from 'three';
import { describe, expect, it } from 'vitest';
import { AvatarRig } from '../src/render/AvatarRig';
import type { PoseOut } from '../src/core/engine';
import type { Q } from '../src/core/math';
import { AvatarEngine } from '../src/core/engine';
import { EMOTION } from '../src/core/presets';

// Synthetic skeleton with deliberately non-identity rest frames (like the Rigify XP
// export): head and upper arms carry a 90-degree Z rest rotation, where the legacy
// jinx-*.glb joints are all world-aligned identity. Engine quaternions are legacy-frame,
// so apply() must retarget them by each bone's rest delta.
const bone = (name: string, parent: T.Object3D, x = 0, y = 0, z = 0, q?: T.Quaternion) => {
  const b = new T.Bone(); b.name = name; b.position.set(x, y, z); if (q) b.quaternion.copy(q); parent.add(b); return b;
};
const qz = (deg: number) => new T.Quaternion().setFromAxisAngle(new T.Vector3(0, 0, 1), deg * Math.PI / 180);
const qx = (deg: number) => new T.Quaternion().setFromAxisAngle(new T.Vector3(1, 0, 0), deg * Math.PI / 180);
function fakeScene(scaleY = 1) {
  const s = scaleY, scene = new T.Group();
  const root = bone('root', scene);
  const pelvis = bone('pelvis', root, 0, .9 * s, 0);
  const spine = bone('spine', pelvis, 0, .1 * s, 0);
  const chest = bone('chest', spine, 0, .13 * s, 0);
  const neck = bone('neck', chest, 0, .19 * s, 0);
  const head = bone('head', neck, 0, .07 * s, 0, qz(90));
  bone('eye_L', head, .03, .1, .05); bone('eye_R', head, -.03, .1, .05);
  const uaL = bone('upperarm_L', chest, .13 * s, .15 * s, 0, qz(90));
  const faL = bone('forearm_L', uaL, .25 * s, 0, 0);
  bone('wrist_L', faL, .22 * s, 0, 0);
  const uaR = bone('upperarm_R', chest, -.13 * s, .15 * s, 0, qz(-90));
  const faR = bone('forearm_R', uaR, -.25 * s, 0, 0);
  bone('wrist_R', faR, -.22 * s, 0, 0);
  for (const sd of ['L', 'R']) {
    const th = bone(`thigh_${sd}`, pelvis, (sd === 'L' ? 1 : -1) * .07, -.03 * s, 0);
    const sh = bone(`shin_${sd}`, th, 0, -.41 * s, 0);
    bone(`ankle_${sd}`, sh, 0, -.32 * s, 0);
    bone(`braid_${sd}_01`, head, 0, .05, 0); bone(`braid_${sd}_02`, head, 0, .05, 0);
  }
  const geo = new T.BufferGeometry();
  geo.setAttribute('position', new T.Float32BufferAttribute([0, 0, 0], 3));
  geo.morphAttributes.position = ['jawOpen', 'eyeBlinkL', 'eyeBlinkR', 'mouthSmileL', 'mouthFunnel', 'mouthPucker', 'mouthRollLower', 'browInnerUp']
    .map(n => { const a = new T.Float32BufferAttribute([0, 0, 0], 3); a.name = n; return a; });
  const face = new T.Mesh(geo); face.name = 'face'; head.add(face);
  return { scene, head, uaL, faL };
}
const makeRig = (scene: T.Object3D) => new (AvatarRig as unknown as new (s: T.Object3D) => AvatarRig)(scene);
const pose = (joints: Record<string, T.Quaternion> = {}, pelvis: [number, number, number] = [0, 0, 0]): PoseOut => ({
  rootPos: [0, 0, 0], rootQ: [0, 0, 0, 1], pelvis,
  joints: new Map<string, Q>(Object.entries(joints).map(([k, q]): [string, Q] => [k, [q.x, q.y, q.z, q.w]])),
  morphs: {}, dent: 0, lounge: 0, crate: 0, floorSpeed: 0, heading: 0, speechMouth: 0,
});
const worldQ = (o: T.Object3D) => o.getWorldQuaternion(new T.Quaternion());

describe('AvatarRig rest-frame retargeting', () => {
  it('preserves the model rest pose when the engine drives identity joints', () => {
    const f = fakeScene(), rig = makeRig(f.scene);
    rig.group.updateMatrixWorld(true);
    const rest = worldQ(f.uaL).clone(), restHead = worldQ(f.head).clone();
    rig.apply(pose());
    rig.group.updateMatrixWorld(true);
    expect(worldQ(f.uaL).angleTo(rest)).toBeLessThan(1e-4);
    expect(worldQ(f.head).angleTo(restHead)).toBeLessThan(1e-4);
  });
  it('places driven bones at legacyWorld * restWorld (not the raw engine quaternion)', () => {
    const f = fakeScene(), rig = makeRig(f.scene);
    rig.group.updateMatrixWorld(true);
    const restUa = worldQ(f.uaL).clone(); // rotZ(90) in this fixture
    const engineQ = qx(-90);              // legacy-frame pose for upperarm_L
    rig.apply(pose({ upperarm_L: engineQ }));
    rig.group.updateMatrixWorld(true);
    const expected = engineQ.clone().multiply(restUa);
    expect(worldQ(f.uaL).angleTo(expected)).toBeLessThan(1e-3);
    expect(worldQ(f.faL).angleTo(expected)).toBeLessThan(1e-3); // undriven child follows
    // …and it is NOT the naive direct-apply result (engine quat as local rotation):
    expect(worldQ(f.uaL).angleTo(engineQ)).toBeGreaterThan(.5);
  });
  it('normalises a differently-scaled skeleton toward legacy height', () => {
    const tall = makeRig(fakeScene(2).scene);
    expect(tall.group.scale.x).toBeLessThan(.99); // span doubled -> scaled down (clamped)
    expect(tall.group.scale.x).toBeGreaterThanOrEqual(.6);
  });
  it('honours ?noscale (group scale stays 1)', () => {
    (globalThis as { location?: unknown }).location = { search: '?xp&noscale' };
    try { expect(makeRig(fakeScene(2).scene).group.scale.x).toBe(1); }
    finally { delete (globalThis as { location?: unknown }).location; }
  });
});

describe('XP expression morphs in engine presets', () => {
  const run = (e: AvatarEngine) => { let p!: PoseOut; for (let i = 0; i < 120; i++) p = e.update(1 / 60, { camera: [0, 1.25, 3], speech: null, userLevel: null }); return p; };
  it('presets carry emo_* weights (rigs without those morphs ignore them)', () => {
    expect(EMOTION.happy.face.emo_happy).toBeGreaterThan(0);
    expect(EMOTION.sad.face.emo_sad).toBeGreaterThan(0);
    expect(EMOTION.angry.face.emo_angry).toBeGreaterThan(0);
    expect(EMOTION.confused.face.emo_curious).toBeGreaterThan(0);
    expect(EMOTION.laughing.face.emo_happy).toBeGreaterThan(0);
    expect(EMOTION.excited.face.emo_surprised).toBeGreaterThan(0);
  });
  it('engine emotion drives emo_happy into PoseOut morphs', () => {
    const e = new AvatarEngine(3); e.setEmotion('happy', 1);
    expect(run(e).morphs.emo_happy ?? 0).toBeGreaterThan(.5);
  });
  it('overrides.morphs (UI chip path, e.g. smirk) lands in PoseOut', () => {
    const e = new AvatarEngine(3); e.overrides.morphs = { emo_smirk: .9 };
    expect(run(e).morphs.emo_smirk ?? 0).toBeCloseTo(.9);
  });
});

describe('XP spine damp (?spine=)', () => {
  const withSearch = (q: string, fn: () => void) => {
    (globalThis as { location?: unknown }).location = { search: q };
    try { fn(); } finally { delete (globalThis as { location?: unknown }).location; }
  };
  it('spine=0 keeps spine/chest at rest despite engine bend', () => {
    withSearch('?xp&spine=0', () => {
      const f = fakeScene(), rig = makeRig(f.scene);
      rig.group.updateMatrixWorld(true);
      const restHead = worldQ(f.head).clone();
      rig.apply(pose({ spine: qx(30), chest: qx(20) }));
      rig.group.updateMatrixWorld(true);
      expect(worldQ(f.head).angleTo(restHead)).toBeLessThan(1e-3);
    });
  });
  it('spine=0.5 halves the spine bend', () => {
    withSearch('?xp&spine=0.5', () => {
      const f = fakeScene(), rig = makeRig(f.scene), spine = rig.bones.get('spine')!;
      rig.apply(pose({ spine: qx(30) }));
      rig.group.updateMatrixWorld(true);
      const ang = worldQ(spine).angleTo(new T.Quaternion()) * 180 / Math.PI;
      expect(Math.abs(ang - 15)).toBeLessThan(2);
    });
  });
});

describe('cursor turntable yaw', () => {
  it('apply() premultiplies the turntable yaw over the engine root rotation', () => {
    const rig = makeRig(fakeScene().scene);
    rig.turn = Math.PI / 2;
    rig.apply(pose());
    const expected = new T.Quaternion().setFromAxisAngle(new T.Vector3(0, 1, 0), Math.PI / 2);
    expect(rig.group.quaternion.angleTo(expected)).toBeLessThan(1e-4);
  });
});

describe('pelvis world-height correction', () => {
  it('world pelvis height matches legacy target on a differently-scaled rig', () => {
    const rig = makeRig(fakeScene(2).scene); // pelvis rest world Y = 1.8 pre-scale, group scale clamped 0.6
    rig.apply(pose({}, [0, -.1, 0]));        // engine offset: target world Y = 0.9092 - 0.1
    rig.group.updateMatrixWorld(true);
    const y = rig.bones.get('pelvis')!.getWorldPosition(new T.Vector3()).y;
    expect(Math.abs(y - .8092)).toBeLessThan(.01);
  });
  it('holds at unit fixture scale too (world target, not local offset)', () => {
    const rig = makeRig(fakeScene(1).scene);
    rig.apply(pose({}, [0, -.05, 0]));
    rig.group.updateMatrixWorld(true);
    const y = rig.bones.get('pelvis')!.getWorldPosition(new T.Vector3()).y;
    expect(Math.abs(y - .8592)).toBeLessThan(.01);
  });
});

describe('gait leg-ratio transfer', () => {
  it('measures scaled leg length vs legacy (fixture: +4.4% at unit scale)', () => {
    const rig = makeRig(fakeScene(1).scene); // leg 0.73 pre-scale, group scale ~1.051
    expect(rig.legRatio).toBeGreaterThan(1.02);
    expect(rig.legRatio).toBeLessThan(1.07);
  });
  it('reflects clamped group scale on the doubled fixture', () => {
    const rig = makeRig(fakeScene(2).scene);
    expect(rig.legRatio).toBeGreaterThan(1.15);
  });
});
