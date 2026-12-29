# SPDX-License-Identifier: GPL-2.0-or-later
"""Restore the two documented 0.3.7 menu actions with versioned .blend copies."""
import os
import re

import bpy
import zz_ohos_modeling as modeling

_WORKSPACE = re.compile(r"Workspace037_[0-9]{8}_[0-9]{6}(?:_[0-9]{3,})?\.blend")
_added = []
_hook = None


def latest():
    # Only our named snapshots are candidates, never any arbitrary .blend in files/.
    root = modeling.projects()
    if not os.path.isdir(root):
        return None
    def sort_key(x):
        # Ties are common on filesystems with low time precision.
        return x.stat(follow_symlinks=False).st_mtime_ns, x.name[:28], int(
            x.name[:-6].split('_')[3] if x.name.count('_')==3 else 0)
    with os.scandir(root) as items:
        entries = (x for x in items if _WORKSPACE.fullmatch(x.name) and x.is_file(follow_symlinks=False))
        chosen = max(entries, key=sort_key, default=None)
    return chosen.name if chosen else None


class WM_OT_ohos_save_blend(bpy.types.Operator):
    bl_idname = "wm.ohos_save_blend"
    bl_label = "Save (.blend)"
    bl_description = "Save a numbered workspace copy without changing the active document"

    def execute(self, context):
        try:
            path = modeling.snapshot("Workspace037")
            print("FILE_SAVE", path, flush=True)
            self.report({'INFO'}, "Saved " + os.path.basename(path))
            return {'FINISHED'}
        except (OSError, RuntimeError, ValueError) as exc:
            self.report({'WARNING'}, "Could not save a copy: " + str(exc))
            return {'CANCELLED'}


class WM_OT_ohos_open_blend(bpy.types.Operator):
    bl_idname = "wm.ohos_open_blend"
    bl_label = "Open (.blend)"
    bl_description = "Reopen the latest saved OHOS workspace, backing up unsaved changes first"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="Reopen latest OHOS workspace?",
            message="Unsaved scene changes will be copied first.", confirm_text="Open")

    def execute(self, context):
        try:
            name = latest()
            if not name:
                self.report({'WARNING'}, "Save an OHOS workspace first")
                return {'CANCELLED'}
            modeling._path_for_existing(name)
            print("FILE_OPEN", name, flush=True)
            result = bpy.ops.ohos.open_copy('EXEC_DEFAULT', filename=name)
            return {'FINISHED'} if 'FINISHED' in result else {'CANCELLED'}
        except (OSError, RuntimeError, ValueError) as exc:
            self.report({'WARNING'}, "Could not open the workspace: " + str(exc))
            return {'CANCELLED'}


def _menu(self, context):
    self.layout.separator()
    self.layout.operator("wm.ohos_save_blend", text="Save OHOS Workspace Copy")
    self.layout.operator("wm.ohos_open_blend", text="Open Latest OHOS Workspace")


def register():
    global _hook
    if _added:
        return
    # An original OHOS core or another extension may already own these identifiers.
    if any(name in dir(bpy.ops.wm) for name in ('ohos_save_blend','ohos_open_blend')):
        return
    try:
        for cls in (WM_OT_ohos_save_blend, WM_OT_ohos_open_blend):
            bpy.utils.register_class(cls)
            _added.append(cls)
        menu = getattr(bpy.types,'TOPBAR_MT_file',None)
        if menu:
            menu.append(_menu)
            _hook = menu
    except Exception:
        unregister()
        raise


def unregister():
    global _hook
    if _hook:
        _hook.remove(_menu)
        _hook = None
    while _added:
        bpy.utils.unregister_class(_added.pop())
