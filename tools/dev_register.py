"""Load the add-on from this checkout for one Blender session, without installing it.

    blender [file.blend] --python tools/dev_register.py

Cleanly unloads any previously installed `cs2_rigs` extension first so the local
checkout always wins even without `--factory-startup`.
"""

import sys
from pathlib import Path

import addon_utils
import bpy

# Unload any installed extension/add-on copy (e.g. bl_ext.user_default.cs2_rigs)
# before importing this checkout so class registrations never collide.
for mod_name in list(sys.modules):
    if mod_name == "cs2_rigs" or mod_name.endswith(".cs2_rigs"):
        try:
            addon_utils.disable(mod_name, default_set=False, handle_error=None)
        except Exception:
            mod = sys.modules.get(mod_name)
            unreg = getattr(mod, "unregister", None)
            if callable(unreg):
                try:
                    unreg()
                except Exception as exc:
                    print(f"cs2_rigs dev_register: skipped unloading {mod_name}: {exc}")
for mod_name in list(sys.modules):
    if mod_name == "cs2_rigs" or mod_name.startswith("cs2_rigs.") or ".cs2_rigs" in mod_name:
        sys.modules.pop(mod_name, None)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402

cs2_rigs.register()


def _refresh():
    # Fill the agent, weapon and clip lists so the panel is usable straight away.
    try:
        bpy.ops.cs2rig.refresh()
    except RuntimeError as exc:
        print("cs2_rigs:", exc)
    return None


bpy.app.timers.register(_refresh, first_interval=0.5)
