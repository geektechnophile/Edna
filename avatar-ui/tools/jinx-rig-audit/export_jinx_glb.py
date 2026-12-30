#!/usr/bin/env python3
"""Export the XP Jinx rig (a COPY of the .blend) to a web-ready GLB.

Run in Blender 4.x on the machine that has the file:
  cp XP_Jinx_Rig.blend XP_Jinx_Rig_COPY.blend
  # 1) run audit_blender_rig.py, then fill bone-mapping.json from its bone list
  blender --background XP_Jinx_Rig_COPY.blend --python export_jinx_glb.py -- \
      --mapping bone-mapping.json --out jinx-xp-full.glb

Or with pip bpy:  python export_jinx_glb.py XP_Jinx_Rig_COPY.blend --mapping ... --out ...

The original .blend is NEVER saved/modified by this script. Work happens in
memory: bones/shape keys are renamed to the canonical names the web engine
requires (`bone-mapping.json`: canonical -> XP source name), then the
selection is exported as binary glTF with morph targets. Afterwards validate
triangle/material counts printed by --audit in audit-report.json; decimate
tiers (high/medium/low) as a manual Blender step per README, or accept the
single full-res export for a first integration test behind a config flag
(keeping the current GLB as fallback is strongly recommended).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Mirror of avatar-ui/src/render/AvatarRig.ts REQUIRED_BONES / REQUIRED_MORPHS.
REQUIRED_BONES = ["root", "pelvis", "spine", "chest", "neck", "head",
                  "upperarm_R", "upperarm_L", "forearm_R", "forearm_L", "wrist_R", "wrist_L",
                  "thigh_R", "thigh_L", "shin_R", "shin_L", "ankle_R", "ankle_L",
                  "eye_R", "eye_L", "braid_R_01", "braid_L_12"]
REQUIRED_MORPHS = ["jawOpen", "eyeBlinkL", "eyeBlinkR", "mouthSmileL",
                   "mouthFunnel", "mouthPucker", "mouthRollLower", "browInnerUp"]


def rename_two_phase(rename: dict[str, str], apply_name, exists, label: str) -> list[str]:
    """Rename via temp names so swaps (L<->R mistakes) can't collide."""
    missing = []
    for canon, src in rename.items():
        if not src:
            missing.append(canon)
    for canon, src in rename.items():
        if src and exists(src):
            apply_name(src, f"__xp_tmp_{canon}")
    for canon, src in rename.items():
        if src and exists(f"__xp_tmp_{canon}"):
            apply_name(f"__xp_tmp_{canon}", canon)
    print(f"[export] {label}: mapped {sum(1 for v in rename.values() if v)}"
          f"{' MISSING: ' + ', '.join(missing) if missing else ''}")
    return missing


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("blend", nargs="?", default=None, help="path to a COPY of the .blend (pip-bpy mode)")
    ap.add_argument("--mapping", required=True, help="bone-mapping.json (canonical -> XP source name)")
    ap.add_argument("--out", default="jinx-xp-full.glb")
    # Blender binary mode: only parse args after `--` (see audit_blender_rig.py).
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    args = ap.parse_args(argv)

    try:
        import bpy  # noqa: PLC0415
    except ImportError:
        print("error: bpy not available. Run inside Blender 4.x "
              "(`blender --background <copy>.blend --python export_jinx_glb.py -- ...`) "
              "or `pip install bpy` in a py3.11/3.12 venv.", file=sys.stderr)
        return 2

    if args.blend:
        bpy.ops.wm.open_mainfile(filepath=str(Path(args.blend).expanduser().resolve()))

    mapping = json.loads(Path(args.mapping).read_text())
    armatures = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    if not armatures:
        print("error: no armature in blend — nothing to export", file=sys.stderr)
        return 1
    arm = armatures[0]
    print(f"[export] armature: {arm.name} ({len(arm.data.bones)} bones)")

    rename_two_phase(
        mapping.get("bones", {}),
        lambda old, new: setattr(arm.data.bones[old], "name", new),
        lambda name: name in arm.data.bones,
        "bones",
    )

    # Shape keys: rename on every mesh that has them (usually head/face).
    morph_map = mapping.get("shape_keys", {})
    for obj in bpy.data.objects:
        if obj.type != "MESH" or not obj.data.shape_keys:
            continue
        kb = obj.data.shape_keys.key_blocks
        rename_two_phase(
            morph_map,
            lambda old, new, kb=kb: setattr(kb[old], "name", new),
            lambda name, kb=kb: name in kb,
            f"shape_keys[{obj.name}]",
        )

    missing_bones = [b for b in REQUIRED_BONES if b not in arm.data.bones]
    face = next((o for o in bpy.data.objects if o.type == "MESH" and o.data.shape_keys
                 and "jawOpen" in o.data.shape_keys.key_blocks), None)
    morph_names = set(face.data.shape_keys.key_blocks.keys()) if face else set()
    missing_morphs = [m for m in REQUIRED_MORPHS if m not in morph_names]
    if missing_bones:
        print(f"[export] WARNING missing canonical bones after mapping: {missing_bones}")
    if missing_morphs:
        print(f"[export] WARNING missing canonical morphs on face mesh: {missing_morphs} "
              "(if the XP rig is bone-driven only, author the Viseme Bake (README Step 3) "
              "and map those pose shapes here instead)")
    if missing_bones or missing_morphs:
        print("[export] AvatarRig.ts will REJECT this GLB until the mapping/authoring is complete. "
              "Exporting anyway for inspection in a viewer.")

    # Select armature + meshes (skip cameras/lights/empties helpers where possible).
    bpy.ops.object.select_all(action="DESELECT")
    selected = 0
    for obj in bpy.data.objects:
        if obj.type in ("ARMATURE", "MESH"):
            try:
                obj.select_set(True)
                selected += 1
            except Exception as exc:  # hidden/excluded objects can't be selected
                print(f"[export] skipping unselectable {obj.name}: {exc}")
    bpy.context.view_layer.objects.active = arm

    out_path = Path(args.out).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wanted = {
        "filepath": str(out_path), "export_format": "GLB", "use_selection": True,
        "export_rest_position_armature": True, "export_yup": True,
        "export_apply": False, "export_morph": True,
        "export_animations": False, "export_skins": True,
        "export_def_bones": True,  # deform bones only: skip Rigify CTRL/cloth helper bones
    }
    try:
        op_props = {p.identifier for p in bpy.ops.export_scene.gltf.get_rna_type().properties}
        kwargs = {k: v for k, v in wanted.items() if k in op_props}
    except Exception as exc:  # introspection unavailable: use long-stable kwargs only
        print(f"[export] operator introspection failed ({exc!r}); using minimal kwargs")
        kwargs = {k: wanted[k] for k in ("filepath", "export_format", "use_selection",
                                         "export_yup", "export_apply", "export_morph",
                                         "export_animations", "export_skins")}
    bpy.ops.export_scene.gltf(**kwargs)
    print(f"[export] selected {selected} objects -> {out_path} ({out_path.stat().st_size/1e6:.1f} MB)")
    print("[export] .blend was NOT saved/modified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
