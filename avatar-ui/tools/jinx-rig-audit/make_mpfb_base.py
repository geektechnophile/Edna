#!/usr/bin/env python3
"""Generate a clean MPFB 2 adult-female A-pose base, headlessly.

Replaces the MPFB GUI steps ("New human -> From scratch", add rig, save).
Run with Blender 4.2+ AFTER the MPFB extension is installed+enabled:

    blender --background --python make_mpfb_base.py -- \\
        --out EdnaBase_Female.blend

What it does:
  * HumanService.create_human() (MPFB basemesh rests in A-pose),
  * sets macro phenotype (gender/age/muscle/weight/proportions/height)
    via HumanObjectProperties.set_value + TargetService.reapply_macro_details,
  * HumanService.add_builtin_rig(human, "game_engine") (53-bone export rig,
    weights imported, basemesh parented to the armature),
  * BAKES all shape keys into the mesh (MPFB stores phenotype as shape
    keys; the downstream fit/export tools need a static mesh),
  * applies object transforms (location/rotation/scale baked, scales 1,1,1),
  * saves ONLY to --out (refuses XP_Jinx filenames; refuses to overwrite
    an existing file unless --force).

It never opens or overwrites the XP rig blend. No skin/clothes/hair are
added (not needed for the anthropometric fit; add a skin later in the GUI
if wanted — the makehuman_system_assets pack provides skins).

Gender note: MPFB docs/comments disagree on the gender slider direction;
empirical reports say 0.0 = female (1.0 gives a ~1.72 m male). This script
defaults to 0.0 and prints the resulting height; if you get ~1.72 m, re-run
with --gender 1.0 --force. Exact stature is normalised later by
anthropometric_fit.py anyway.
"""
from __future__ import annotations

import argparse
import importlib
import sys
import traceback
from pathlib import Path


def dynamic_import(absolute_package_str, key):
    """Official MPFB script-sample quirk: extensions live at unknown module paths."""
    for amod in sys.modules:
        if amod.endswith(absolute_package_str):
            mpfb_mod = importlib.import_module(amod)
            if not hasattr(mpfb_mod, key):
                raise AttributeError(f"Module {amod} does not have attribute {key}")
            return getattr(mpfb_mod, key)
    raise ValueError(f"No module found with name ending in {absolute_package_str}")


def ensure_mpfb(bpy):
    """Return (HumanService, TargetService, HumanObjectProperties), enabling MPFB if needed."""
    try:
        return (dynamic_import("mpfb.services.humanservice", "HumanService"),
                dynamic_import("mpfb.services.targetservice", "TargetService"),
                dynamic_import("mpfb.entities.objectproperties", "HumanObjectProperties"))
    except ValueError:
        pass
    for module in ("bl_ext.blender_org.mpfb", "bl_ext.user_default.mpfb"):
        try:
            bpy.ops.preferences.addon_enable(module=module)
            print(f"[mpfb-base] enabled extension {module}")
            return (dynamic_import("mpfb.services.humanservice", "HumanService"),
                    dynamic_import("mpfb.services.targetservice", "TargetService"),
                    dynamic_import("mpfb.entities.objectproperties", "HumanObjectProperties"))
        except Exception as exc:  # noqa: BLE001 - try next candidate / report below
            print(f"[mpfb-base] could not enable {module}: {exc}")
    raise RuntimeError(
        "MPFB services not found. Install+enable the extension first (Blender 4.2+): "
        "fresh 4.2 prefs have online access OFF, which makes extension sync abort with "
        "'Online access required' — enable it once, then install: "
        "blender --background --python-expr \"import bpy; "
        "bpy.context.preferences.system.use_online_access=True; bpy.ops.wm.save_userpref()\" "
        "&& blender --command extension install --sync --enable mpfb ; "
        "then re-run WITHOUT --factory-startup.")


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", default="EdnaBase_Female.blend")
    p.add_argument("--gender", type=float, default=0.0, help="0.0=female (default), 1.0=male")
    p.add_argument("--age", type=float, default=0.5, help="0.5 = young adult")
    p.add_argument("--muscle", type=float, default=0.35)
    p.add_argument("--weight", type=float, default=0.45)
    p.add_argument("--proportions", type=float, default=0.5)
    p.add_argument("--height", type=float, default=0.5, help="macro height slider; fit script normalises exact stature")
    p.add_argument("--rig", default="game_engine", help="'game_engine' (default) or 'default'")
    p.add_argument("--force", action="store_true", help="overwrite --out if it exists")
    return p.parse_args(argv)


def accumulate_deltas(basis_flat, deltas):
    """basis + sum(weight * delta) over flat xyz lists. Pure/testable."""
    out = list(basis_flat)
    for delta, weight in deltas:
        if weight == 0.0:
            continue
        for i, dv in enumerate(delta):
            out[i] += weight * dv
    return out


def resolve_relative(kb, basis, key_blocks):
    """Relative shape of a key block, across Blender API variants.

    Blender 4.2 Python exposes no 'relative_to' attribute on ShapeKey;
    other versions property may be a ShapeKey or a name. MPFB/MakeHuman
    keys are relative to Basis, which is the fallback.
    """
    rel = getattr(kb, "relative_to", None)
    if rel is None:
        rel = getattr(kb, "relative_key", None)
    if rel is None:
        return basis
    if isinstance(rel, str):
        for other in key_blocks:
            if other.name == rel:
                return other
        return basis
    return rel


def bake_shape_keys(obj, bpy):
    """Bake all shape keys into Basis manually.

    NOTE: bpy.ops.object.shape_key_apply_all does not exist in Blender 4.2 —
    accumulate each (unmuted) key's weighted delta over its relative_to
    shape into the Basis coordinates instead, then clear the shape keys.
    MPFB/MakeHuman keys are relative to Basis, so this is exact.
    """
    me = obj.data
    if not (me and getattr(me, "shape_keys", None)):
        return
    keys = me.shape_keys
    basis = keys.key_blocks[0]
    n = len(basis.data)
    basis_flat = [0.0] * (3 * n)
    basis.data.foreach_get("co", basis_flat)
    deltas = []
    for kb in keys.key_blocks[1:]:
        if kb.mute:
            continue
        rel = resolve_relative(kb, basis, keys.key_blocks)
        rel_flat = [0.0] * (3 * n)
        rel.data.foreach_get("co", rel_flat)
        kb_flat = [0.0] * (3 * n)
        kb.data.foreach_get("co", kb_flat)
        deltas.append(([c - r for c, r in zip(kb_flat, rel_flat)], float(kb.value)))
    basis.data.foreach_set("co", accumulate_deltas(basis_flat, deltas))
    basis.data.update()
    bpy.context.view_layer.objects.active = obj
    for o in bpy.context.selected_objects:
        o.select_set(False)
    obj.select_set(True)
    try:
        bpy.ops.object.shape_key_clear()
    except Exception as exc:  # noqa: BLE001
        print(f"[mpfb-base] WARNING could not clear shape keys after bake: {exc} "
              "(Basis is baked; leftover keys sit at zero delta)")
    print(f"[mpfb-base] baked {len(deltas)} shape keys on {obj.name!r}")


def apply_transforms(obj, bpy):
    bpy.context.view_layer.objects.active = obj
    for o in bpy.context.selected_objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)


def bbox_height(obj, bpy):
    bpy.context.view_layer.update()
    corners = [obj.matrix_world @ __import__("mathutils").Vector(c) for c in obj.bound_box]
    zs = [c.z for c in corners]
    return max(zs) - min(zs)


def main():
    import bpy  # noqa: PLC0415 - only available inside Blender

    args = parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    out = Path(args.out).expanduser()
    if "XP_Jinx" in out.name:
        raise SystemExit("[mpfb-base] REFUSING to write to an XP rig filename — "
                         "the original rig must never be overwritten.")
    out_path = out.resolve()
    if out_path.exists() and not args.force:
        raise SystemExit(f"[mpfb-base] {out_path} already exists; delete it or pass --force.")

    HumanService, TargetService, HumanObjectProperties = ensure_mpfb(bpy)

    try:
        human = HumanService.create_human(feet_on_ground=True)
    except TypeError:
        human = HumanService.create_human()
    print(f"[mpfb-base] created basemesh {human.name!r} ({len(human.data.vertices)} verts)")

    phenotype = {"gender": args.gender, "age": args.age, "muscle": args.muscle,
                 "weight": args.weight, "proportions": args.proportions, "height": args.height}
    for key, value in phenotype.items():
        try:
            HumanObjectProperties.set_value(key, value, entity_reference=human)
        except Exception as exc:  # noqa: BLE001
            print(f"[mpfb-base] WARNING set_value({key!r}) failed: {exc}")
    TargetService.reapply_macro_details(human)
    print(f"[mpfb-base] phenotype applied: {phenotype}")

    before = {o.name for o in bpy.data.objects}
    HumanService.add_builtin_rig(human, args.rig)
    armatures = [o for o in bpy.data.objects if o.type == "ARMATURE" and o.name not in before]
    print(f"[mpfb-base] rig {args.rig!r} added; new armatures: {[a.name for a in armatures]}")

    bake_shape_keys(human, bpy)
    for obj in [human, *armatures]:
        try:
            apply_transforms(obj, bpy)
        except Exception as exc:  # noqa: BLE001
            print(f"[mpfb-base] WARNING transform_apply failed on {obj.name!r}: {exc} "
                  "(fit script measures evaluated world space, so this is non-fatal)")

    h = bbox_height(human, bpy)
    print(f"[mpfb-base] base height {h:.3f} m (pre-fit; anthropometric_fit.py sets exact 1.524 m)")
    if h > 1.75:
        print(f"[mpfb-base] WARNING height {h:.2f} m suggests the gender slider direction is "
              "inverted in this MPFB version — re-run with --gender 1.0 --force for female.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_path))
    print(f"[mpfb-base] saved {out_path}")
    print("[mpfb-base] next: blender --background EdnaBase_Female.blend "
          "--python ../jinx-rig-audit/anthropometric_fit.py -- --out EdnaBase_Female_FITTED.blend")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        print("[mpfb-base] FAILED — see traceback above; "
              "check 'blender --version' >= 4.2 and that MPFB is installed+enabled.")
        raise SystemExit(1)
