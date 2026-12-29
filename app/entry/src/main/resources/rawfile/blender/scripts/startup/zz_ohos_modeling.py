# SPDX-License-Identifier: GPL-2.0-or-later
"""Additional 3D View controls for 今朝3D."""
import bpy
import os
import time

bl_info = {
    "name": "今朝3D 建模",
    "author": "Blender OHOS project",
    "version": (0, 3, 81),
    "blender": (4, 3, 0),
    "location": "View3D > Sidebar > 今朝3D",
    "category": "3D View",
}
VERSION = "0.3.81"
SHORTCUT = "Ctrl Alt J"
_keymap = []
_registered = []
_hook = None
_last_mode = None
_probe_done = False


def _device_dir():
    # The 0.3.7 resource location varies. Use the sandbox enclosing this script.
    here = os.path.abspath(os.path.dirname(__file__))
    while here != os.path.dirname(here):
        if os.path.basename(here) == "files" and here.startswith("/data/"):
            return here
        here = os.path.dirname(here)
    return None


def projects():
    override = os.environ.get("OHOS_BLENDER_PROJECTS")
    if override:
        return os.path.abspath(override)
    base = _device_dir()
    if base:
        return os.path.join(base, "BlenderProjects")
    if os.path.abspath(__file__).startswith("/data/"):
        raise OSError("Cannot find the application files directory")
    return os.path.join(os.path.expanduser("~"), "BlenderProjects")


def project_files():
    root = projects()
    if not os.path.isdir(root):
        return []
    with os.scandir(root) as entries:
        records = [(e.stat().st_mtime_ns, e.name) for e in entries
                   if e.name.lower().endswith(".blend") and e.is_file(follow_symlinks=False)]
    return [name for _, name in sorted(records, reverse=True)]


def _path_for_existing(name):
    if not name or name != os.path.basename(name) or not name.lower().endswith(".blend"):
        raise ValueError("Choose a project from the list")
    target = os.path.join(projects(), name)
    if os.path.islink(target) or not os.path.isfile(target):
        raise OSError("Missing project or unsupported shortcut")
    # Blender 4.5 supports uncompressed, gzip, and Zstandard files.
    with open(target, "rb") as f:
        prefix = f.read(12)
    if len(prefix) < 12 or not prefix.startswith((b"BLENDER", b"\x1f\x8b", b"\x28\xb5\x2f\xfd")):
        raise ValueError("Unrecognized .blend file")
    return target


def snapshot(tag="Model"):
    root = projects()
    os.makedirs(root, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    stem = tag + "_" + stamp
    path = os.path.join(root, stem + ".blend")
    i = 0
    while os.path.lexists(path) or os.path.lexists(path + "@"):
        i += 1
        path = os.path.join(root, stem + "_%03d.blend" % i)
    result = bpy.ops.wm.save_as_mainfile('EXEC_DEFAULT', filepath=path, copy=True,
                                        relative_remap=True, check_existing=True, compress=False)
    if 'FINISHED' not in result:
        raise RuntimeError("Save failed")
    _path_for_existing(os.path.basename(path))
    return path


def _touch_views(context):
    wm = getattr(context, "window_manager", None)
    if not wm:
        return
    for win in wm.windows:
        if not win.screen:
            continue
        for a in win.screen.areas:
            if a.type == 'VIEW_3D':
                for r in a.regions:
                    if r.type in {'HEADER', 'UI'}:
                        r.tag_redraw()


def _heartbeat():
    global _last_mode, _probe_done
    try:
        c = bpy.context
        ob = getattr(c, 'active_object', None)
        mode = (getattr(c, 'mode', None), ob.as_pointer() if ob else 0,
                ob.mode if ob else None)
        if mode != _last_mode:
            _touch_views(c)
            _last_mode = mode
        if not _keymap:
            _bind_key()
        if not _probe_done and _device_dir():
            # A small marker differentiates a verified Python load from a file transfer.
            root = projects()
            os.makedirs(root, exist_ok=True)
            path = os.path.join(root, "ohos_modeling_status.txt")
            with open(path + ".new", "w", encoding="utf8") as f:
                f.write("module=" + VERSION + "\nblender=" + bpy.app.version_string +
                        "\nkeymap=" + str(bool(_keymap)) + "\ntime=" + str(int(time.time())) + "\n")
            os.replace(path + ".new", path)
            _probe_done = True
    except (AttributeError, ReferenceError, RuntimeError, OSError) as exc:
        if not _probe_done:
            print("OHOS_MODELING: registration check:", exc)
            _probe_done = True
        return 2.0
    return 0.4


class OHOS_OT_snapshot(bpy.types.Operator):
    bl_idname = "ohos.snapshot"
    bl_label = "Save New Copy"
    bl_description = "Save a time-stamped project copy. Keep the current file and its name"

    def execute(self, context):
        try:
            name = os.path.basename(snapshot())
        except Exception as exc:
            self.report({'ERROR'}, "Copy not saved: " + str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "Saved " + name)
        _touch_views(context)
        return {'FINISHED'}


class OHOS_OT_open_copy(bpy.types.Operator):
    bl_idname = "ohos.open_copy"
    bl_label = "Open Project"
    bl_description = "Open without loading its layout or running embedded scripts. Save unsaved edits first"
    filename: bpy.props.StringProperty(name="Project", options={'SKIP_SAVE'})

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="Open " + self.filename + "?",
            message="Unsaved scene edits will be copied first.", confirm_text="Open")

    def execute(self, context):
        try:
            target = _path_for_existing(self.filename)
            if bpy.data.is_dirty:
                snapshot("BeforeOpen")
            result = bpy.ops.wm.open_mainfile('EXEC_DEFAULT', filepath=target, load_ui=False,
                                             use_scripts=False, display_file_selector=False)
            if 'FINISHED' not in result:
                return {'CANCELLED'}
        except Exception as exc:
            self.report({'ERROR'}, "Open cancelled: " + str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class OHOS_OT_quad_patch(bpy.types.Operator):
    """An all-quad reference surface for testing precision mesh operations"""
    bl_idname = "ohos.quad_patch"
    bl_label = "Quad Surface"
    bl_description = "Create a curved, evenly indexed quad panel at the 3D cursor"
    bl_options = {'REGISTER', 'UNDO'}
    columns: bpy.props.IntProperty(name="Columns", default=12, min=2, max=256)
    rows: bpy.props.IntProperty(name="Rows", default=8, min=2, max=256)
    length: bpy.props.FloatProperty(name="Length", default=3.0, min=0.001, unit='LENGTH')
    width: bpy.props.FloatProperty(name="Width", default=1.6, min=0.001, unit='LENGTH')
    crown: bpy.props.FloatProperty(name="Crown", default=0.24, unit='LENGTH')

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and context.collection is not None

    def execute(self, context):
        nx, ny = self.columns, self.rows
        verts, faces = [], []
        for j in range(ny+1):
            v = 2.0*j/ny-1.0
            for i in range(nx+1):
                u = 2.0*i/nx-1.0
                verts.append((u*self.length/2, v*self.width/2, self.crown*(1-u*u)*(1-v*v)))
                if i < nx and j < ny:
                    a = j*(nx+1)+i
                    faces.append((a, a+1, a+nx+2, a+nx+1))
        mesh = bpy.data.meshes.new("Quad surface")
        mesh.from_pydata(verts, [], faces)
        mesh.update()
        obj = bpy.data.objects.new("Quad surface", mesh)
        context.collection.objects.link(obj)
        obj.location = context.scene.cursor.location
        for other in list(context.selected_objects):
            other.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        return {'FINISHED'}


class OHOS_OT_mesh_mode(bpy.types.Operator):
    bl_idname = "ohos.mesh_mode"
    bl_label = "Switch Mesh Mode"
    bl_description = "Toggle the active mesh between Object Mode and Edit Mode"

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        return ob and ob.type == 'MESH' and context.mode in {'OBJECT', 'EDIT_MESH'}

    def execute(self, context):
        goal = 'EDIT' if context.mode == 'OBJECT' else 'OBJECT'
        result = bpy.ops.object.mode_set(mode=goal)
        _touch_views(context)
        if 'FINISHED' not in result or context.active_object.mode != goal:
            return {'CANCELLED'}
        return {'FINISHED'}


class OHOS_MT_projects(bpy.types.Menu):
    bl_label = "Saved Copies"
    bl_idname = "OHOS_MT_projects"

    def draw(self, context):
        try:
            names = project_files()
        except OSError as e:
            self.layout.label(text=str(e))
            return
        if not names:
            self.layout.label(text="No .blend copies yet")
        self.layout.operator_context = 'INVOKE_DEFAULT'
        for name in names:
            self.layout.operator("ohos.open_copy", text=name).filename = name


def _ops(layout, context, compact):
    if context.mode in {'EDIT_MESH', 'OBJECT'}:
        editing = context.mode == 'EDIT_MESH'
        layout.label(text="Edit Mode" if editing else "Object Mode")
        layout.operator("ohos.mesh_mode", text="Exit Edit Mode" if editing else "Enter Edit Mode")
    else:
        layout.label(text=context.mode.replace("_", " ").title())
    layout.operator("ohos.snapshot", text="Save New Copy")
    layout.menu("OHOS_MT_projects", text="Open Copy")
    if hasattr(bpy.types, 'TOPBAR_MT_editor_menus'):
        layout.menu("TOPBAR_MT_editor_menus", text="今朝3D 菜单")
    if compact and context.window and not context.screen.show_fullscreen:
        layout.template_ID(context.window, "workspace")
    layout.separator()
    if context.mode == 'EDIT_MESH':
        buttons = [('mesh.extrude_region_move', "Extrude"), ('mesh.inset', "Inset"),
                   ('mesh.bevel', "Bevel"), ('mesh.loopcut_slide', "Loop Cut"),
                   ('mesh.bridge_edge_loops', "Bridge"), ('mesh.tris_convert_to_quads', "Tris to Quads"),
                   ('mesh.subdivide', "Subdivide"), ('mesh.remove_doubles', "Merge by Distance")]
        for k, (op, label) in enumerate(buttons):
            if k % 2 == 0:
                row = layout.row(align=True) if compact else layout
            row.operator_context = 'INVOKE_REGION_WIN'
            row.operator(op, text=label)
    elif context.mode == 'OBJECT':
        layout.operator("ohos.quad_patch", text="Add Quad Surface")
        if context.active_object and context.active_object.type == 'MESH':
            layout.separator()
            for key, name in [('MIRROR', 'Mirror'), ('SUBSURF', 'Subdivision Surface'),
                              ('SOLIDIFY', 'Solidify'), ('BEVEL', 'Bevel')]:
                layout.operator("object.modifier_add", text=name).type = key
    layout.separator()
    row = layout.row(align=True) if compact else layout
    row.operator("ed.undo", text="Undo")
    row.operator("ed.redo", text="Redo")


class OHOS_MT_tools(bpy.types.Menu):
    bl_label = "今朝3D 建模"
    bl_idname = "OHOS_MT_tools"

    def draw(self, context):
        _ops(self.layout, context, False)


class OHOS_PT_tools(bpy.types.Panel):
    bl_label = "Modeling"
    bl_idname = "OHOS_PT_tools"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "今朝3D"

    def draw(self, context):
        _ops(self.layout, context, True)
        self.layout.label(text=SHORTCUT + "  /  " + VERSION)


def _header(self, context):
    self.layout.menu("OHOS_MT_tools", text="今朝3D")


def _bind_key():
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name='3D View', space_type='VIEW_3D')
        key = km.keymap_items.new('wm.call_menu', 'J', 'PRESS', ctrl=True, alt=True)
        key.properties.name = "OHOS_MT_tools"
        _keymap.append((km, key))


_CLASSES = (OHOS_OT_snapshot, OHOS_OT_open_copy, OHOS_OT_quad_patch, OHOS_OT_mesh_mode,
            OHOS_MT_projects, OHOS_MT_tools, OHOS_PT_tools)


def register():
    global _hook, _last_mode, _probe_done
    if _registered:
        return
    _last_mode, _probe_done = None, False
    try:
        for cls in _CLASSES:
            bpy.utils.register_class(cls)
            _registered.append(cls)
        hook = getattr(bpy.types, 'VIEW3D_MT_editor_menus', None)
        if hook and os.getenv("BLENDER_OHOS_EXTRA_MENU") == "1":
            hook.append(_header)
            _hook = hook
        _bind_key()
        bpy.app.timers.register(_heartbeat, first_interval=0.8, persistent=True)
    except Exception:
        unregister()
        raise
    print("OHOS_MODELING", VERSION, "registered")


def unregister():
    global _hook
    if bpy.app.timers.is_registered(_heartbeat):
        bpy.app.timers.unregister(_heartbeat)
    if _hook:
        _hook.remove(_header)
        _hook = None
    while _keymap:
        km, item = _keymap.pop()
        km.keymap_items.remove(item)
    while _registered:
        bpy.utils.unregister_class(_registered.pop())


if __name__ == "__main__":
    register()
