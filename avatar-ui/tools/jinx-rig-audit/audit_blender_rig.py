#!/usr/bin/env python3
"""Headless audit of XP_Jinx_Rig.blend (Step 1 of the rig reconstruction plan).

Usage (pick one, on the machine that has the .blend file):

  # A) Blender binary (recommended, Ubuntu 24.04: `sudo apt install blender`)
  #    Run from the repo root (paths below), or from the folder holding the
  #    .blend+UI files use --python ../jinx-rig-audit/audit_blender_rig.py
  cp XP_Jinx_Rig.blend XP_Jinx_Rig_COPY.blend      # never work on the original
  blender --background /path/to/XP_Jinx_Rig_COPY.blend \
      --python avatar-ui/tools/jinx-rig-audit/audit_blender_rig.py -- \
      --out audit-report.json --ui-script /path/to/XP_Jinx_rig_ui_blender_4.0x.py

  # B) pip bpy wheel in a venv (python 3.11 for bpy 4.1, 3.12 for bpy >= 4.2)
  pip install bpy
  python audit_blender_rig.py XP_Jinx_Rig_COPY.blend --out audit-report.json \
      --ui-script XP_Jinx_rig_ui_blender_4.0x.py

The script NEVER saves the .blend. It reports: Blender/file versions, bone
collections, bones + constraints (FK/IK, pole targets, broken targets),
custom-property switches, drivers (incl. broken ones), facial bones,
shape keys checked against ARKit-canonical and viseme name sets, mesh
triangle counts, materials/shader nodes (glTF compatibility), modifiers,
actions/NLA, hair curves and physics — plus cross-checks of bone/collection
names referenced by the Rigify UI script against what actually exists.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path

ARKIT_CANONICAL = [
    "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight", "chinRaiserB", "chinRaiserT",
    "dimpleLeft", "dimpleRight", "eyeBlinkLeft", "eyeBlinkRight",
    "eyeLookDownLeft", "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight",
    "eyeLookOutLeft", "eyeLookOutRight", "eyeLookUpLeft", "eyeLookUpRight",
    "eyeSquintLeft", "eyeSquintRight", "eyeWideLeft", "eyeWideRight",
    "jawForward", "jawLeft", "jawOpen", "jawRight",
    "lipCornerPullerLeft", "lipCornerPullerRight", "lipStretcherLeft", "lipStretcherRight",
    "mouthClose", "mouthDimpleLeft", "mouthDimpleRight", "mouthFrownLeft", "mouthFrownRight",
    "mouthFunnel", "mouthLeft", "mouthLowerDownLeft", "mouthLowerDownRight",
    "mouthPressLeft", "mouthPressRight", "mouthPucker", "mouthRight",
    "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper",
    "mouthSmileLeft", "mouthSmileRight", "mouthStretchLeft", "mouthStretchRight",
    "mouthUpperUpLeft", "mouthUpperUpRight", "noseSneerLeft", "noseSneerRight", "tongueOut",
]
VISEME_TOKENS = {
    "oculus": ["sil", "pp", "ff", "th", "dd", "kk", "ch", "ss", "nn", "rr", "aa", "ih", "oh", "ou"],
    "preston_blair": ["mbp", "fv", "lth", "dental", "shch", "wq", "aoche"],
}
FACE_TOKENS = ["jaw", "lip", "mouth", "cheek", "brow", "eyelid", "lid", "eye", "tongue",
               "chin", "forehead", "nose", "ear", "smile", "frown", "blink", "sneer"]


def blend_header(path: Path) -> dict:
    """Pure-python .blend header parse: magic + version digits (no bpy needed)."""
    try:
        with path.open("rb") as fh:
            head = fh.read(16)
    except OSError as exc:
        return {"readable": False, "error": str(exc)}
    if len(head) < 12 or not head.startswith(b"BLENDER"):
        return {"readable": False, "error": "not a .blend file (missing BLENDER magic)"}
    ver = head[9:12].decode("ascii", "replace")
    return {
        "readable": True,
        "pointer_size": 8 if head[7:8] == b"-" else 4,
        "endian": "little" if head[8:9] == b"v" else "big",
        "blend_version": f"{ver[0]}.{ver[1]}.{ver[2]}" if ver.isdigit() else ver,
        "file_size_bytes": path.stat().st_size,
    }


def safe(fn, default=None):
    try:
        return fn()
    except Exception as exc:  # audit must report, not crash
        return default if default is not None else f"<error: {exc!r}>"


def audit(bpy, ui_script: Path | None) -> dict:
    report: dict = {}
    report["blender_version"] = bpy.app.version_string
    report["blend_filepath"] = bpy.data.filepath
    report["rigify_addon_enabled"] = safe(
        lambda: bpy.context.preferences.addons.get("rigify") is not None, None)

    # --- drivers (broken detection) -------------------------------------
    def driver_issues(drivers, owner: str) -> list[dict]:
        # animation_data.drivers holds FCurves; the Driver (variables/type)
        # lives on fcurve.driver. Read variables from there.
        out = []
        for drv in drivers or []:
            inner = getattr(drv, "driver", drv)
            broken = []
            for var in getattr(inner, "variables", []) or []:
                for tgt in getattr(var, "targets", []) or []:
                    if getattr(tgt, "id", None) is None:
                        broken.append(var.name)
            is_valid = getattr(inner, "is_valid", getattr(drv, "is_valid", True))
            if broken or not is_valid:
                out.append({"owner": owner, "data_path": drv.data_path,
                            "array_index": drv.array_index, "broken_variables": broken,
                            "driver_type": getattr(inner, "type", None)})
        return out

    report["broken_drivers"] = []
    for coll_name in ("objects", "armatures", "meshes"):
        for item in getattr(bpy.data, coll_name):
            ad = getattr(item, "animation_data", None)
            if ad:
                report["broken_drivers"] += driver_issues(list(ad.drivers), item.name)
    for mesh in bpy.data.meshes:
        sk = mesh.shape_keys
        if sk and sk.animation_data:
            report["broken_drivers"] += driver_issues(list(sk.animation_data.drivers), f"{mesh.name}.shape_keys")

    # --- armatures --------------------------------------------------------
    armatures = []
    for obj in bpy.data.objects:
        if obj.type != "ARMATURE":
            continue
        data = obj.data
        collections = []
        for coll in getattr(data, "collections", []) or []:
            collections.append({
                "name": coll.name, "is_visible": coll.is_visible, "is_solo": coll.is_solo,
                "bones": safe(lambda c=coll: [b.name for b in c.bones], []),
            })
        bones = []
        for bone in data.bones:
            pose = obj.pose.bones.get(bone.name)
            constraints = []
            if pose:
                for con in pose.constraints:
                    entry = {"type": con.type, "name": con.name, "influence": con.influence,
                             "mute": con.mute, "is_valid": safe(lambda c=con: c.is_valid, None),
                             "target": getattr(con.target, "name", None), "subtarget": con.subtarget}
                    if con.type == "IK":
                        entry.update({
                            "chain_count": con.chain_count,
                            "pole_target": getattr(con.pole_target, "name", None),
                            "pole_subtarget": con.pole_subtarget,
                            "use_tail": con.use_tail, "use_location": con.use_location,
                        })
                    constraints.append(entry)
            bones.append({
                "name": bone.name, "parent": bone.parent.name if bone.parent else None,
                "use_deform": bone.use_deform, "use_connect": bone.use_connect,
                "length": round(float(bone.length), 4),
                "collections": [c["name"] for c in collections if bone.name in c["bones"]],
                "custom_props": sorted(pose.keys()) if pose else [],
                "constraints": constraints,
                "is_facial_candidate": any(t in bone.name.lower() for t in FACE_TOKENS),
                "use_limit_rotation": bool(pose.use_limit_rotation) if pose else None,
            })
        armatures.append({
            "object": obj.name, "bone_count": len(bones), "bones": bones,
            "collections": collections,
            "armature_custom_props": sorted(data.keys()),
            "pose_position": data.pose_position,
        })
    report["armatures"] = armatures

    # --- meshes / materials / shape keys ----------------------------------
    meshes_out = []
    total_tris = 0
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        m = obj.data
        m.calc_loop_triangles()
        tris = len(m.loop_triangles)
        total_tris += tris
        shape_keys = []
        if m.shape_keys:
            shape_keys = [{
                "name": kb.name, "value": round(float(kb.value), 4),
                "slider_min": round(float(kb.slider_min), 3), "slider_max": round(float(kb.slider_max), 3),
                "vertex_index_count": len(kb.data),
            } for kb in m.shape_keys.key_blocks]
        names_lower = [sk["name"].lower() for sk in shape_keys]
        def has_token(tok: str) -> bool:
            return any(tok == n or tok in n for n in names_lower)
        meshes_out.append({
            "object": obj.name, "mesh": m.name,
            "vertices": len(m.vertices), "triangles": tris,
            "vertex_groups": [g.name for g in obj.vertex_groups],
            "materials": [s.material.name if s.material else None for s in obj.material_slots],
            "modifiers": [{"name": md.name, "type": md.type,
                           "levels_render": getattr(md, "levels", None),
                           "ratio": getattr(md, "ratio", None)} for md in obj.modifiers],
            "uv_layers": [uv.name for uv in m.uv_layers],
            "shape_keys": shape_keys,
            "arkit_matches": [a for a in ARKIT_CANONICAL if a.lower() in names_lower],
            "viseme_matches": {k: [t for t in toks if has_token(t)] for k, toks in VISEME_TOKENS.items()},
            "parent": obj.parent.name if obj.parent else None,
        })
    report["meshes"] = meshes_out
    report["total_triangles_viewport"] = total_tris

    materials = []
    for mat in bpy.data.materials:
        nodes = []
        surface_from = None
        if mat.use_nodes and mat.node_tree:
            for node in mat.node_tree.nodes:
                nodes.append(node.type)
            for node in mat.node_tree.nodes:
                if node.type == "OUTPUT_MATERIAL":
                    for inp in node.inputs:
                        if inp.name == "Surface" and inp.links:
                            surface_from = inp.links[0].from_node.type
        materials.append({
            "name": mat.name, "use_nodes": bool(mat.use_nodes),
            "has_principled": "BSDF_PRINCIPLED" in nodes,
            "surface_input_from": surface_from,
            "gltf_risk": surface_from not in (None, "BSDF_PRINCIPLED"),
            "node_types": sorted(set(nodes)),
        })
    report["materials"] = materials
    report["images"] = [{"name": im.name, "size": list(im.size),
                         "filepath": im.filepath, "source": im.source} for im in bpy.data.images]

    # --- animation data -----------------------------------------------------
    report["actions"] = []
    for act in bpy.data.actions:
        info = {"name": act.name, "frame_range": [float(act.frame_range[0]), float(act.frame_range[1])]}
        info["fcurves"] = safe(lambda a=act: len(a.fcurves), None)  # legacy API (<=4.3)
        report["actions"].append(info)
    report["nla"] = []
    for obj in bpy.data.objects:
        ad = obj.animation_data
        if ad and ad.nla_tracks:
            for track in ad.nla_tracks:
                for strip in track.strips:
                    report["nla"].append({"object": obj.name, "track": track.name,
                                          "strip": strip.name, "action": strip.action.name if strip.action else None,
                                          "frame_start": strip.frame_start, "frame_end": strip.frame_end})
    report["curves_objects"] = [{"object": o.name, "type": o.type} for o in bpy.data.objects if o.type == "CURVES"]
    report["linked_libraries"] = [lib.filepath for lib in bpy.data.libraries]

    # --- UI script cross-check ---------------------------------------------
    if ui_script and ui_script.exists():
        text = ui_script.read_text(errors="replace")
        all_bones = {b["name"] for a in armatures for b in a["bones"]}
        all_colls = {c["name"] for a in armatures for c in a["collections"]}
        refs_coll = sorted(set(re.findall(r'collection\["([^"]+)"\]', text)))
        refs_bone = sorted(set(re.findall(r'(?:pose\.)?bones\["([^"]+)"\]', text)))
        report["ui_script"] = {
            "path": str(ui_script),
            "collection_refs": refs_coll, "collection_refs_missing_in_blend": [c for c in refs_coll if c not in all_colls],
            "bone_refs_count": len(refs_bone), "bone_refs_missing_in_blend": [b for b in refs_bone if b not in all_bones][:50],
            "operators_registered": sorted(set(re.findall(r'register_class\((\w+)\)', text))),
            "deprecated_hints": [tok for tok in ("use_insertkey_xyz_to_rgb", "use_keyframe_insert_needed", "lock_rotations_4d")
                                 if tok in text],
        }

    # --- summary flags -------------------------------------------------------
    switches = sorted({k for a in armatures for b in a["bones"] for k in b["custom_props"]
                       if any(t in k.lower() for t in ("ik", "fk", "pole"))})
    report["summary"] = {
        "armature_count": len(armatures),
        "total_bones": sum(a["bone_count"] for a in armatures),
        "ik_fk_switch_props": switches,
        "ik_constraints": sum(1 for a in armatures for b in a["bones"] for c in b["constraints"] if c["type"] == "IK"),
        "broken_constraints": [f"{b['name']}:{c['name']}" for a in armatures for b in a["bones"]
                               for c in b["constraints"] if c.get("is_valid") is False],
        "facial_bones": [b["name"] for a in armatures for b in a["bones"] if b["is_facial_candidate"]],
        "meshes_with_shape_keys": [m["object"] for m in meshes_out if len(m["shape_keys"]) > 1],
        "any_arkit_matches": sorted({x for m in meshes_out for x in m["arkit_matches"]}),
        "any_viseme_matches": {k: sorted({t for m in meshes_out for t in v}) for k, v in
                               {k: v for m in meshes_out for k, v in m["viseme_matches"].items()}.items()},
        "gltf_risk_materials": [m["name"] for m in materials if m["gltf_risk"]],
    }
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("blend", nargs="?", default=None, help="path to a COPY of XP_Jinx_Rig.blend (pip-bpy mode)")
    ap.add_argument("--out", default="audit-report.json")
    ap.add_argument("--ui-script", default=None)
    # Blender binary mode: sys.argv contains Blender's own CLI
    # (--background, --python, ...). Only args after `--` belong to us.
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    args = ap.parse_args(argv)

    out_path = Path(args.out)
    blend_path = Path(args.blend).expanduser() if args.blend else None
    header = blend_header(blend_path) if blend_path else {"readable": None, "note": "blend already loaded by Blender binary; path from bpy.data.filepath in report"}
    ui_script = Path(args.ui_script).expanduser() if args.ui_script else None

    try:
        import bpy  # noqa: PLC0415  (pip wheel or Blender's bundled python)
    except ImportError:
        report = {
            "status": "bpy_not_available",
            "blend_header": header,
            "next_step": "Install Blender 4.x (`sudo apt install blender` on Ubuntu 24.04) and run: "
                         "blender --background <COPY>.blend --python audit_blender_rig.py -- --out audit-report.json "
                         "--ui-script XP_Jinx_rig_ui_blender_4.0x.py  (or pip install bpy in a py3.11/3.12 venv).",
        }
        out_path.write_text(json.dumps(report, indent=2) + "\n")
        print(f"[audit] bpy not importable — wrote {out_path} with header info + instructions.")
        return 2

    if blend_path:
        bpy.ops.wm.open_mainfile(filepath=str(blend_path.resolve()))
        header = blend_header(blend_path)

    report = audit(bpy, ui_script)
    report = {"status": "ok", "blend_header": header, **report}
    out_path.write_text(json.dumps(report, indent=2, default=str) + "\n")
    s = report["summary"]
    print(f"[audit] Blender {report['blender_version']} | bones={s['total_bones']} "
          f"IK={s['ik_constraints']} switches={s['ik_fk_switch_props']}")
    print(f"[audit] shape-key meshes={s['meshes_with_shape_keys']} ARKit matches={len(s['any_arkit_matches'])} "
          f"visemes={s['any_viseme_matches']}")
    print(f"[audit] broken drivers={len(report['broken_drivers'])} broken constraints={s['broken_constraints']} "
          f"glTF-risk materials={s['gltf_risk_materials']}")
    print(f"[audit] wrote {out_path} (blend file was NOT saved/modified)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
