import * as T from 'three';
import { describe, expect, it } from 'vitest';
import { AvatarRig } from '../src/render/AvatarRig';
import type { PoseOut } from '../src/core/engine';
import type { Q } from '../src/core/math';
import type { Morphs } from '../src/core/lipsync';
import { AvatarEngine } from '../src/core/engine';
import { EMOTION } from '../src/core/presets';

// Synthetic skeleton with legacy-style world-aligned identity rest frames (like
// jinx-*.glb): engine quaternions are legacy bone-local rotations, so apply()
// sets them directly on the matching bones.
const bone = (name: string, parent: T.Object3D, x = 0, y = 0, z = 0) => {
  const b = new T.Bone(); b.name = name; b.position.set(x, y, z); parent.add(b); return b;
};
const qx = (deg: number) => new T.Quaternion().setFromAxisAngle(new T.Vector3(1, 0, 0), deg * Math.PI / 180);
function fakeScene() {
  const scene = new T.Group();
  const root = bone('root', scene);
  const pelvis = bone('pelvis', root, 0, .9, 0);
  const spine = bone('spine', pelvis, 0, .1, 0);
  const chest = bone('chest', spine, 0, .13, 0);
  const neck = bone('neck', chest, 0, .19, 0);
  const head = bone('head', neck, 0, .07, 0);
  bone('eye_L', head, .03, .1, .05); bone('eye_R', head, -.03, .1, .05);
  const uaL = bone('upperarm_L', chest, .13, .15, 0);
  const faL = bone('forearm_L', uaL, .25, 0, 0);
  bone('wrist_L', faL, .22, 0, 0);
  const uaR = bone('upperarm_R', chest, -.13, .15, 0);
  const faR = bone('forearm_R', uaR, -.25, 0, 0);
  bone('wrist_R', faR, -.22, 0, 0);
  for (const sd of ['L', 'R']) {
    const th = bone(`thigh_${sd}`, pelvis, (sd === 'L' ? 1 : -1) * .07, -.03, 0);
    const sh = bone(`shin_${sd}`, th, 0, -.41, 0);
    bone(`ankle_${sd}`, sh, 0, -.32, 0);
    bone(`braid_${sd}_01`, head, 0, .05, 0); bone(`braid_${sd}_02`, head, 0, .05, 0);
  }
  const geo = new T.BufferGeometry();
  geo.setAttribute('position', new T.Float32BufferAttribute([0, 0, 0], 3));
  geo.morphAttributes.position = ['jawOpen', 'eyeBlinkL', 'eyeBlinkR', 'mouthSmileL', 'mouthFunnel', 'mouthPucker', 'mouthRollLower', 'browInnerUp']
    .map(n => { const a = new T.Float32BufferAttribute([0, 0, 0], 3); a.name = n; return a; });
  const face = new T.Mesh(geo); face.name = 'face'; head.add(face);
  return { scene, head, uaL, faL, face };
}
const makeRig = (scene: T.Object3D) => new (AvatarRig as unknown as new (s: T.Object3D) => AvatarRig)(scene);
const pose = (joints: Record<string, T.Quaternion> = {}, pelvis: [number, number, number] = [0, 0, 0], morphs: Morphs = {}): PoseOut => ({
  rootPos: [0, 0, 0], rootQ: [0, 0, 0, 1], pelvis,
  joints: new Map<string, Q>(Object.entries(joints).map(([k, q]): [string, Q] => [k, [q.x, q.y, q.z, q.w]])),
  morphs, dent: 0, lounge: 0, crate: 0, floorSpeed: 0, heading: 0, speechMouth: 0,
});
const worldQ = (o: T.Object3D) => o.getWorldQuaternion(new T.Quaternion());

describe('AvatarRig direct legacy-frame apply', () => {
  it('sets engine joint quaternions directly on matching bones', () => {
    const f = fakeScene(), rig = makeRig(f.scene);
    const engineQ = qx(-90);
    rig.apply(pose({ upperarm_L: engineQ }));
    rig.group.updateMatrixWorld(true);
    expect(worldQ(f.uaL).angleTo(engineQ)).toBeLessThan(1e-3);
    expect(worldQ(f.faL).angleTo(engineQ)).toBeLessThan(1e-3); // undriven child follows its parent
  });
  it('leaves undriven branches at rest', () => {
    const f = fakeScene(), rig = makeRig(f.scene);
    rig.group.updateMatrixWorld(true);
    const restHead = worldQ(f.head).clone();
    rig.apply(pose({ upperarm_L: qx(-90) }));
    rig.group.updateMatrixWorld(true);
    expect(worldQ(f.head).angleTo(restHead)).toBeLessThan(1e-4);
  });
  it('pelvis engine offset moves the pelvis bone directly', () => {
    const rig = makeRig(fakeScene().scene);
    rig.apply(pose({}, [0, -.05, 0]));
    rig.group.updateMatrixWorld(true);
    const y = rig.bones.get('pelvis')!.getWorldPosition(new T.Vector3()).y;
    expect(Math.abs(y - .85)).toBeLessThan(.01); // fixture pelvis rest Y .9 + engine offset -.05
  });
  it('writes PoseOut morph weights onto the face mesh', () => {
    const f = fakeScene(), rig = makeRig(f.scene);
    rig.apply(pose({}, [0, 0, 0], { jawOpen: .5 }));
    const idx = f.face.morphTargetDictionary!.jawOpen!;
    expect(f.face.morphTargetInfluences![idx]).toBeCloseTo(.5);
  });
});

describe('engine preset morphs (legacy canonical set)', () => {
  const run = (e: AvatarEngine) => { let p!: PoseOut; for (let i = 0; i < 120; i++) p = e.update(1 / 60, { camera: [0, 1.25, 3], speech: null, userLevel: null }); return p; };
  it('presets carry canonical legacy morphs', () => {
    expect(EMOTION.happy.face.mouthSmileL).toBeGreaterThan(0);
    expect(EMOTION.sad.face.browInnerUp).toBeGreaterThan(0);
    expect(EMOTION.angry.face.browDownL).toBeGreaterThan(0);
    expect(EMOTION.laughing.face.jawOpen).toBeGreaterThan(0);
  });
  it('engine emotion drives mouthSmileL into PoseOut morphs', () => {
    const e = new AvatarEngine(3); e.setEmotion('happy', 1);
    expect(run(e).morphs.mouthSmileL ?? 0).toBeGreaterThan(.4);
  });
  it('overrides.morphs lands in PoseOut', () => {
    const e = new AvatarEngine(3); e.overrides.morphs = { jawOpen: .9 };
    expect(run(e).morphs.jawOpen ?? 0).toBeCloseTo(.9);
  });
});

describe('face geometry smoothing (subdivision + Taubin + topo normals)', () => {
  const gridGeo = (n: number, ridge = false, splitCorner = false) => {
    const geo = new T.BufferGeometry();
    const P: number[] = [], N: number[] = [], idx: number[] = [];
    for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
      const center = ridge && i === 1 && j === 1 && n === 3;
      P.push(i * .01, j * .01, center ? .01 : 0); N.push(0, 0, 1);
    }
    const at = (i: number, j: number) => j * n + i;
    for (let j = 0; j < n - 1; j++) for (let i = 0; i < n - 1; i++)
      idx.push(at(i, j), at(i + 1, j), at(i, j + 1), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1));
    if (splitCorner) { // duplicate of corner vert 0, offset 2 mm in z (within weld tol), bent triangle
      const dup = P.length / 3;
      P.push(0, 0, .002); N.push(1, 0, 0);
      idx.push(dup, at(1, 0), at(0, 1));
    }
    geo.setAttribute('position', new T.Float32BufferAttribute(P, 3));
    geo.setAttribute('normal', new T.Float32BufferAttribute(N, 3));
    geo.setIndex(idx);
    geo.morphAttributes.position = ['jawOpen', 'eyeBlinkL', 'eyeBlinkR', 'mouthSmileL', 'mouthFunnel', 'mouthPucker', 'mouthRollLower', 'browInnerUp']
      .map(nm => { const a = new T.Float32BufferAttribute(new Float32Array((P.length / 3) * 3), 3); a.name = nm; return a; });
    return geo;
  };
  it('subdivides the face twice (morphs included), midpoints on edges, planar normals stay smooth', () => {
    const f = fakeScene(), geo = gridGeo(4, false, true);
    const tris0 = geo.index!.count / 3;
    f.face.geometry.dispose(); f.face.geometry = geo;
    makeRig(f.scene);
    expect(geo.index!.count).toBe(tris0 * 48); // two midpoint levels on 'face': tris x16, x3 indices each
    const pos = geo.attributes.position as T.BufferAttribute;
    // first level-1 midpoint appended was edge (0,1) -> (0.005,0,0); originals keep indices
    const mid = new T.Vector3().fromBufferAttribute(pos, 17);
    expect(mid.x).toBeCloseTo(.005, 3);
    expect(Math.abs(mid.y)).toBeLessThan(.001);
    expect(Math.abs(mid.z)).toBeLessThan(.001);
    // every morph target subdivided to the new vertex count
    for (const a of geo.morphAttributes.position!) expect(a.count).toBe(pos.count);
    // planar patch corner shades smooth +z after topo-normal rebuild
    const nrm = geo.attributes.normal as T.BufferAttribute;
    expect(new T.Vector3().fromBufferAttribute(nrm, 0).z).toBeGreaterThan(.9);
  });
  it('Taubin-relaxes a centre ridge without flattening the patch', () => {
    const f = fakeScene(), geo = gridGeo(3, true);
    f.face.geometry.dispose(); f.face.geometry = geo;
    makeRig(f.scene);
    const pos = geo.attributes.position as T.BufferAttribute;
    const z = (i: number) => pos.getZ(i);
    expect(z(4)).toBeGreaterThan(0);        // centre ridge survives (feature preserved)
    expect(z(4)).toBeLessThan(.01);         // ...but is relaxed from .01 (subdivision + clamped Taubin)
    expect(Math.abs(z(0))).toBeLessThan(.001); // corners stay put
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
