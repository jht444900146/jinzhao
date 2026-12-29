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
    bl_description = "打开最近保存的今朝3D工作区，先备份尚未保存的修改"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="重新打开最近的今朝3D工作区？",
            message="Unsaved scene changes will be copied first.", confirm_text="Open")

    def execute(self, context):
        try:
            name = latest()
            if not name:
                self.report({'WARNING'}, "请先保存今朝3D工作区")
                return {'CANCELLED'}
            modeling._path_for_existing(name)
            print("FILE_OPEN", name, flush=True)
            result = bpy.ops.ohos.open_copy('EXEC_DEFAULT', filename=name)
            return {'FINISHED'} if 'FINISHED' in result else {'CANCELLED'}
        except (OSError, RuntimeError, ValueError) as exc:
            self.report({'WARNING'}, "Could not open the workspace: " + str(exc))
            return {'CANCELLED'}


class WM_OT_jinzhao_export_blend(bpy.types.Operator):
    bl_idname = "wm.jinzhao_export_blend"
    bl_label = "另存副本到鸿蒙文件"
    bl_description = "先在应用内保存最新副本，再通过系统选择器导出 .blend。保留当前工程和文件名"
    folder: bpy.props.StringProperty(
        name="新文件夹", default="", options={'SKIP_SAVE'},
        description="留空可直接选择保存位置。填写名称后，先选择新文件夹的上一级目录")

    def invoke(self, context, event):
        self.folder = ""
        return context.window_manager.invoke_props_dialog(self, width=380, confirm_text="保存副本并选择位置")

    def draw(self, context):
        col = self.layout.column()
        col.label(text="留空可直接选择保存位置。")
        col.label(text="填写文件夹名后，请选择它的上一级目录。")
        col.prop(self, "folder")
        col.label(text="当前文件保持不变，外部贴图请单独备份。", icon='INFO')

    def execute(self, context):
        import _bpy
        import re
        folder = self.folder
        try:
            if folder and (
                    folder != folder.strip() or folder.startswith('.') or folder.endswith('.') or
                    len(folder.encode('utf-16-le')) > 128 or
                    re.search(r'[\\/:*?"<>|%\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]', folder) or
                    re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', folder)):
                raise ValueError("请输入新文件夹名称，不要输入路径或特殊字符")
            path = modeling.snapshot("Model")
        except Exception as exc:
            self.report({'ERROR'}, "未生成工程副本：" + str(exc))
            return {'CANCELLED'}
        name = os.path.basename(path)
        try:
            if not _bpy._ohos_document_copy(name, folder):
                raise RuntimeError("picker unavailable")
        except Exception:
            self.report({'WARNING'}, "仅保存在应用内：" + name + "。请在主窗口按 Ctrl+Alt+Shift+S 导出")
            return {'CANCELLED'}
        self.report({'INFO'}, "已保留应用内副本 " + name + "，系统导出尚未完成")
        return {'FINISHED'}


def _menu(self, context):
    self.layout.separator()
    self.layout.operator("wm.ohos_save_blend", text="保存今朝3D工作区副本")
    self.layout.operator("wm.ohos_open_blend", text="打开最近的今朝3D工作区")


def register():
    global _hook
    if _added:
        return
    # An original OHOS core or another extension may already own these identifiers.
    if any(name in dir(bpy.ops.wm) for name in ('ohos_save_blend','ohos_open_blend')):
        return
    try:
        for cls in (WM_OT_ohos_save_blend, WM_OT_ohos_open_blend, WM_OT_jinzhao_export_blend):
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
