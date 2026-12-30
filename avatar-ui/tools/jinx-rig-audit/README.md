# XP Jinx Rig — audit, readiness & reconstruction plan

Source kit (Drive `3d-models/Jinx Character Rig Blender/`):
`XP_Jinx_Rig.blend` (278.9 MB, 2024-12-05) + Rigify UI scripts for Blender
3.6x and 4.0x. The aim: judge honestly whether this rig can drive a
real-time conversational avatar (idle, emotion, lip-sync) in Edna's web
engine, and rebuild cleanly from it if it can.

**Status: blend audit not yet run.** The 279 MB blend cannot be pulled into
the sandbox (Drive connector caps downloads at 100 MB; no Blender there),
so this folder contains the exact audit/export tooling and the architecture
to execute on your Ubuntu machine, plus a provisional scoreboard based on
the UI script (identifiably a Rigify-generated rig UI — see
`audit-report.json`). Nothing below about bones/shape keys is guessed: rows
that depend on the .blend are marked pending the audit run.

## Run the audit (your machine, ~1 minute)

```bash
sudo apt install blender            # Ubuntu 24.04 -> Blender 4.0.x
cp XP_Jinx_Rig.blend XP_Jinx_Rig_COPY.blend   # NEVER touch the original

# Option A — from the repository root:
blender --background /path/to/XP_Jinx_Rig_COPY.blend \
    --python avatar-ui/tools/jinx-rig-audit/audit_blender_rig.py -- \
    --out audit-report.json --ui-script /path/to/XP_Jinx_rig_ui_blender_4.0x.py

# Option B — from the folder containing the .blend + UI script
# (e.g. avatar-ui/tools/JinxRigBlender):
blender --background XP_Jinx_Rig_COPY.blend \
    --python ../jinx-rig-audit/audit_blender_rig.py -- \
    --out audit-report.json --ui-script XP_Jinx_rig_ui_blender_4.0x.py
```

Note: `--python avatar-ui/tools/...` only works from the repo root. If your
prompt already ends in `.../Edna/avatar-ui`, that path doubles to
`avatar-ui/avatar-ui/...` and Blender reports "could not be opened" — use
Option B (or absolute paths) instead. A `Detected N dependency cycles`
line on load is Blender/depsgraph noise from the rig's own
constraints/drivers, printed before the audit runs; it is non-fatal as
long as `audit-report.json` is written. (Observed on Blender 4.0.2: all 78
cycles are in the secondary spline chains — `Shoes_Cloth_CTRL.*`,
`Hair_CTRL.*`, `FWD_Hair_*` — where each segment Damped-Tracks the next
while bone parenting runs back the other way. Core body/face chains were
not among them. Blender evaluates these with cycle-breaking; they do not
affect a rest-pose GLB export.) Also note the load message "scripts
disabled … skipping 'XP_Jinx_rig_ui_blender_3.6x.py'": the blend embeds the
3.6x UI script as a text block that won't auto-run with trusted scripts
off — for GUI panel use on Blender 4.x, run the provided 4.0x file manually
(the audit does not need the panel).

Alternative without a Blender binary (Python 3.11 venv for bpy 4.1,
3.12 for bpy ≥ 4.2): `pip install bpy && python audit_blender_rig.py XP_Jinx_Rig_COPY.blend --out audit-report.json --ui-script XP_Jinx_rig_ui_blender_4.0x.py`.
The script never saves the blend. It emits JSON: versions, bone
collections, every bone + constraints (IK/pole/broken targets), FK/IK
switch custom-properties, drivers (incl. broken), facial-bone candidates,
shape keys checked against ARKit-canonical and Oculus/Blair viseme name
sets, triangle counts, materials with glTF-risk shader nodes, modifiers,
actions/NLA, hair-curve objects, linked libraries, and a cross-check of
every collection/bone name the UI script references.

## Readiness scoreboard (provisional — blend rows pending audit)

| Capability | Verdict | Evidence / what the audit must confirm |
|---|---|---|
| Conversational idle (breathing, weight shift, nods, auto-blink) | **NEEDS MAPPING** | Rigify spine/head/limb rigs support FK posing; no idle clip is authored by the UI script. Edna's TS engine already generates idle/blink/saccades procedurally — reuse it, drive XP bones instead of assuming clips. |
| Pose library (wave, point, explain, crossed arms, think…) | **NEEDS MAPPING** | Rigify generic-snap + limb IK↔FK snap/bake operators present ⇒ poses can be baked to FK actions. Whether named pose actions already exist is an audit `actions` question. |
| Facial emotion presets | **NEEDS AUDIT → likely NEEDS AUTHORING** | Stock Rigify face (if the metarig included it) gives jaw/brow/eye bones, not emotion shape presets. Audit lists facial bones + any shape keys; presets then map to bones or authored shapes. |
| Accurate lip-sync | **NEEDS AUDIT → NEEDS MAPPING or AUTHORING** | Decision fork in Architecture below: ARKit/Oculus viseme shape keys present ⇒ direct mapping; bone-only face ⇒ author canonical viseme poses and bake to shape keys. |
| Real-time web export (.glb) | **NEEDS MAPPING** | 279 MB blend implies sculpt-res meshes/textures; glTF path needs Principled conversion check (`gltf_risk_materials`), decimation tiers, bone rename mapping (`export_jinx_glb.py`), morph validation. |
| Headless Blender render (.mp4) | **READY (fallback)** | If web export stalls, the same rig can render talking clips in Blender — but that's not an interactive avatar; treat as fallback only. |

Effort estimates (engineer + Blender artist time, after audit):
mapping-only path (shape keys exist, counts sane) **2–4 days**;
bone-only face needing viseme bake + 8 emotion presets **1–2 weeks**;
if retopology/re-bake is forced by >500k tris or Cycles-only shaders,
**2–4 weeks**. The web engine side (bone/morph rename adapter, tier
loading) is the smaller half in all paths.

## Architecture (when the audit lands)

Keep Edna's existing layered engine (`src/core/engine.ts`: posture → idle →
emotion → conversation → gesture → gaze → face → speech) — it already
implements the layering the brief asks for, with no layer overwriting
another. The XP rig feeds it as a new GLB tier set, not a new engine:

1. **Base/Posture layer** — XP root/pelvis/spine FK (baked from Rigify
   snap poses; IK is a Blender-side authoring aid, exported rig is FK).
2. **Idle layer** — procedural TS idle (breathing, drift, blink 2.5–5 s
   randomised, saccades, look-aways) unchanged, retargeted by bone map.
3. **Gesture layer** — named poses baked in Blender via Rigify snap/bake,
   exported as GLB animations *or* (simpler, matches current engine)
   re-authored as joint-space presets from the bake. Braid secondary
   motion stays TS Verlet physics (XP cloth/hair bones, if any, are
   checked by the audit; GLB hair bones export as normal bones).
4. **Gaze layer** — eye bones look at camera (existing), head follows;
   map XP eye_R/eye_L equivalents via `bone-mapping.json`.
5. **Emotion layer** — presets (neutral/happy/sad/excited/angry/confused/
   laughing today; smirk/curious/surprised/serious are additions) mapped
   to face bones and/or shape keys per audit outcome.
6. **Speech layer** — visemes → jaw + lip shapes with attack/release
   easing and bilabial closure hold (already in `lipsync.ts`); audio-energy
   head/brow emphasis peaks reuse the conversation layer.

### Lip-sync: two honest branches

- **Direct shape-key path** (audit finds ARKit/Oculus shapes): map phoneme
  timelines (Rhubarb/Whisper+MFA) onto shape-key weights 1:1, jaw coupled
  via `jawOpen`, export morphs with `export_jinx_glb.py`. Fastest.
- **Bone-to-viseme bake** (bone-only face): author canonical viseme poses
  (Rest, A/I, E, O, U, MBP, FV, L/TH, WQ, SH/CH) on XP facial bones in
  Blender, bake each to a shape key on the face mesh, then treat as (a).
- Either way the GLB must end with the morphs `AvatarRig.ts` requires
  (`jawOpen, eyeBlinkL/R, mouthSmileL, mouthFunnel, mouthPucker,
  mouthRollLower, browInnerUp`) — the exporter warns by name when missing.

### Deterministic command contract

One JSON object per utterance/gesture beat, translated by an adapter into
the existing protocol-v1/session events (no ad-hoc `bpy` calls at runtime):

```json
{
  "emotion": "happy",
  "gesture_pose": "explain",
  "gaze_target": "camera",
  "audio_path": "segment-3.wav",
  "lip_sync_visemes": [{ "t": 0.00, "name": "sil" }, { "t": 0.12, "name": "aa" }],
  "duration_sec": 2.4
}
```

`emotion` → engine emotion preset; `gesture_pose` → gesture preset name
(wave/point/explain…); `gaze_target` → `"camera"` or `{x,y,z}` world point;
`lip_sync_visemes` → speech segment viseme timeline (engine smooths and
couples jaw); `duration_sec` → beat length for hold/return blending.

## Build plan (gated — don't skip steps)

1. **Audit** the copy (commands above); replace provisional
   `audit-report.json`; fill the scoreboard verdicts.
2. **Decide branch** (direct shape keys vs viseme bake) from audit summary
   (`any_arkit_matches` / `any_viseme_matches` / facial bones).
3. **Fill `bone-mapping.json`** from the template using audit bone/shape-key
   names (canonical → XP source). No renaming in the original .blend.
4. **Export** with `export_jinx_glb.py` on the copy; confirm zero missing
   canonical bones/morphs (or author the bake from step 2 and re-export).
5. **Tiers in Blender** (on copies): Decimate to ≤150k (high) / ≤60k
   (medium) / ≤25k (low) tris, check tri counts from the audit baseline;
   convert any Cycles-only shading to Principled (audit lists them).
6. **Integrate behind a flag**: point Stage3D's model tier at the XP GLBs
   only after a load test passes `AvatarRig` validation in-browser; keep
   current `jinx-*.glb` as instant fallback. Re-run vitest/typecheck/build.
7. **Lip-sync parity check**: play a known viseme timeline, screenshot/
   inspect mouth shapes vs Blender reference poses; tune jaw coupling.

Safety rules: work only on copies of the blend; scripts never save it;
commit only the audit/export code + resulting GLBs (never the 279 MB
source), and keep the current rigged GLB until step 6 passes.
