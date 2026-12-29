# SPDX-License-Identifier: GPL-2.0-or-later
"""Additional 3D View controls for 今朝3D."""
import bpy
import os
import re
import struct
import time

bl_info = {
    "name": "今朝3D 建模",
    "author": "Blender OHOS project",
    "version": (0, 4, 0),
    "blender": (4, 3, 0),
    "location": "View3D > Sidebar > 今朝3D",
    "category": "3D View",
}
VERSION = "0.4.0"
_keymap = []
_registered = []
_hook = None
_last_mode = None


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


_COPY = re.compile(r"((?:Model|BeforeOpen|Workspace037)_[0-9]{8}_[0-9]{6})(?:_([0-9]{3,}))?\.blend")


def _project_key(record):
    mtime, name = record
    match = _COPY.fullmatch(name)
    if not match:
        return True, mtime, name, 0, name
    stem = match[1]
    return not stem.startswith("BeforeOpen_"), mtime, stem, int(match[2] or 0), name


def project_files():
    root = projects()
    if not os.path.isdir(root):
        return []
    with os.scandir(root) as entries:
        records = [(e.stat().st_mtime_ns, e.name) for e in entries
                   if e.name.lower().endswith(".blend") and e.is_file(follow_symlinks=False)]
    return [name for _, name in sorted(records, key=_project_key, reverse=True)]


def _path_for_existing(name, *, with_stamp=False):
    if not name or name != os.path.basename(name) or not name.lower().endswith(".blend"):
        raise ValueError("Choose a project from the list")
    target = os.path.join(projects(), name)
    if os.path.islink(target) or not os.path.isfile(target):
        raise OSError("Missing project or unsupported shortcut")
    # Older, imported and compressed files retain the native reader's format policy.
    with open(target, "rb") as f:
        st = os.fstat(f.fileno())
        stamp = _stamp(st)
        prefix = f.read(min(17, st.st_size))
        if len(prefix) != min(17, st.st_size):
            raise OSError("Short project header read")
        if len(prefix) < 12 or not prefix.startswith((b"BLENDER", b"\x1f\x8b", b"\x28\xb5\x2f\xfd")):
            raise ValueError("Unrecognized .blend file")
        if _COPY.fullmatch(name):
            version = None
            if prefix.startswith(b"BLENDER-v405") or prefix == b"BLENDER17-01v0405":
                version = 405
            elif prefix.startswith(b"BLENDER-v500") or prefix == b"BLENDER17-01v0500":
                version = 500
            elif prefix.startswith(b"BLENDER17-01") and len(prefix) < 17:
                raise ValueError("Truncated project header")
            if version is not None:
                f.seek(0)
                # Linked scenes are allowed. Never isolate or rename an existing file.
                _check_snapshot(f, st.st_size, version, False)
        if _stamp(os.fstat(f.fileno())) != stamp or _stamp(os.lstat(target)) != stamp:
            raise OSError("Project changed during validation")
    return (target, stamp) if with_stamp else target


class _InvalidSnapshot(ValueError):
    pass


def _check_snapshot(stream, size, version, local_scene):
    """Check only our new uncompressed 64-bit little-endian Blender output."""
    def exact(n):
        data = stream.read(n)
        if len(data) != n:
            raise OSError('Short snapshot read')
        return data
    small = b'BLENDER-v%03d' % version
    large = b'BLENDER17-01v%04d' % version
    header = exact(min(size, len(large)))
    if header.startswith(small):
        pos, fmt = len(small), struct.Struct('<4siQii')
    elif header == large:
        pos, fmt = len(large), struct.Struct('<4siQqq')
    else:
        raise _InvalidSnapshot('Unexpected snapshot format')
    end = size - fmt.size
    if end <= pos:
        raise _InvalidSnapshot('Short snapshot')
    stream.seek(end)
    if exact(fmt.size) != b'ENDB' + bytes(fmt.size-4):
        raise _InvalidSnapshot('Missing final ENDB')
    glob = scene = dna = False
    blocks = 0
    while pos < end:
        if end-pos < fmt.size:
            raise _InvalidSnapshot('Truncated block header')
        stream.seek(pos)
        raw = exact(fmt.size)
        if fmt.size == 24:
            code, length, _, sdna, count = fmt.unpack(raw)
        else:
            code, sdna, _, length, count = fmt.unpack(raw)
        pos += fmt.size
        if (code in (b'ENDB', bytes(4)) or length <= 0 or length > end-pos
                or sdna < 0 or count <= 0):
            raise _InvalidSnapshot('Invalid snapshot block')
        if code == b'GLOB':
            if glob or sdna == 0 or count != 1 or length < 64:
                raise _InvalidSnapshot('Invalid GLOB')
            glob = True
        elif code == b'SC\0\0':
            if not glob or sdna == 0 or count != 1 or length < 64:
                raise _InvalidSnapshot('Invalid scene block')
            scene = True
        elif code == b'DNA1':
            if (pos+length != end or length < 32 or count != 1 or sdna != 0
                    or exact(8) != b'SDNANAME'):
                raise _InvalidSnapshot('Invalid or misplaced DNA1')
            dna = True
        pos += length
        blocks += 1
    if pos != end or not glob or not dna or (local_scene and not scene):
        raise _InvalidSnapshot('Missing required snapshot blocks')
    return blocks


def _stamp(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink


def _isolate_snapshot(path, stamp):
    # Never move a pre-existing or changed file. Reserve a fresh destination on POSIX,
    # where plain rename would silently replace an existing destination.
    for i in range(100):
        target = path + '.incomplete' + ('.%d' % i if i else '')
        if _stamp(os.lstat(path)) != stamp:
            break
        try:
            if os.name == 'nt':
                os.rename(path, target)  # Fails if the destination already exists.
            else:
                fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                try:
                    reserved = _stamp(os.fstat(fd))
                finally:
                    os.close(fd)
                if (not reserved[1] or reserved[2] or reserved[5] != 1
                        or _stamp(os.lstat(target)) != reserved or _stamp(os.lstat(path)) != stamp):
                    break
                os.replace(path, target)
            return target
        except FileExistsError:
            continue
    raise OSError('Could not isolate incomplete copy')


def _verify_snapshot(path, known, local_scene):
    st = os.lstat(path)
    if (not os.path.isfile(path) or os.path.islink(path) or not st.st_ino
            or st.st_nlink != 1 or (st.st_dev,st.st_ino) in known):
        raise OSError('Cannot establish new copy identity')
    stamp = _stamp(st)
    with open(path, 'rb') as stream:
        if _stamp(os.fstat(stream.fileno())) != stamp:
            raise OSError('Snapshot changed before validation')
        major, minor = bpy.app.version[:2]
        try:
            _check_snapshot(stream, st.st_size, major*100+minor, local_scene)
        except _InvalidSnapshot as error:
            invalid = str(error)
        else:
            invalid = None
        if _stamp(os.fstat(stream.fileno())) != stamp:
            raise OSError('Snapshot changed during validation')
    if _stamp(os.lstat(path)) != stamp:
        raise OSError('Snapshot replaced during validation')
    if invalid:
        isolated = _isolate_snapshot(path, stamp)
        raise ValueError(invalid + '. Kept as ' + os.path.basename(isolated))


def snapshot(tag="Model"):
    from zz_ohos_paint_save0313 import check_clean
    check_clean()
    root = projects()
    os.makedirs(root, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    stem = tag + "_" + stamp
    # Never fill an earlier gap. A low precision mtime tie is resolved by
    # workspace.latest() using the largest suffix. Reserve Blender history
    # names too, as saving a copy may rotate .blend1 through .blend99.
    occupied = re.compile(re.escape(stem) + r"(?:_([0-9]{3,}))?\.blend(?:@|[0-9]{1,2})?", re.I)
    i = 0
    known = set()
    with os.scandir(root) as entries:
        for item in entries:
            st = item.stat(follow_symlinks=False)
            known.add((st.st_dev,st.st_ino))
            match = occupied.fullmatch(item.name)
            if match:
                i = max(i, 1 + int(match[1] or 0))
    path = os.path.join(root, stem + ("_%03d" % i if i else "") + ".blend")
    while os.path.lexists(path) or os.path.lexists(path + "@"):
        i += 1
        path = os.path.join(root, stem + "_%03d.blend" % i)
    local_scene = any(scene.library is None for scene in bpy.data.scenes)
    result = bpy.ops.wm.save_as_mainfile('EXEC_DEFAULT', filepath=path, copy=True,
                                        relative_remap=True, check_existing=True, compress=False)
    if 'FINISHED' not in result:
        raise RuntimeError("Save failed")
    _verify_snapshot(path, known, local_scene)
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
    global _last_mode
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
    except (AttributeError, ReferenceError, RuntimeError, OSError):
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
            target, stamp = _path_for_existing(self.filename, with_stamp=True)
            from zz_ohos_paint_save0313 import check_clean
            check_clean(opening=True)
            if bpy.data.is_dirty:
                snapshot("BeforeOpen")
            if _stamp(os.lstat(target)) != stamp:
                raise OSError("Project changed before opening")
            result = bpy.ops.wm.open_mainfile('EXEC_DEFAULT', filepath=target, load_ui=False,
                                             use_scripts=False, display_file_selector=False)
            if 'FINISHED' not in result:
                return {'CANCELLED'}
        except Exception as exc:
            self.report({'ERROR'}, "Open cancelled: " + str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class OHOS_OT_mesh_mode(bpy.types.Operator):
    bl_idname = "ohos.mesh_mode"
    bl_label = "Switch Mesh Mode"
    bl_description = "Toggle the active mesh between Object Mode and Edit Mode"

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if not ob or ob.type != 'MESH':
            return False
        if context.mode == 'EDIT_MESH':
            return True
        # mode_set checks object eligibility. editmode_toggle also checks the mesh ID.
        return (context.mode == 'OBJECT' and bpy.ops.object.mode_set.poll()
                and bpy.ops.object.editmode_toggle.poll())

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
        recovery = False
        for name in names:
            if not recovery and name.startswith("BeforeOpen_") and _COPY.fullmatch(name):
                recovery = True
                self.layout.separator()
                self.layout.label(text="Recovery copies saved before opening")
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


def _tools_shortcut(context):
    # Only a resolved runtime map reflects disabled or remapped add-on items.
    try:
        maps = context.window_manager.keyconfigs.user.keymaps
        km = maps.find('3D View', space_type='VIEW_3D', region_type='WINDOW')
        if km:
            for item in km.keymap_items:
                if (item.active and item.idname == 'wm.call_menu' and
                        getattr(item.properties, 'name', '') == OHOS_MT_tools.bl_idname and
                        item.map_type == 'KEYBOARD' and item.type != 'NONE' and
                        item.value == 'PRESS' and not item.any):
                    if any(other != item and other.active and item.compare(other)
                           for other in km.keymap_items):
                        continue
                    label = item.to_string().strip()
                    if label:
                        return label
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        pass
    return ''


class OHOS_PT_tools(bpy.types.Panel):
    bl_label = "Modeling"
    bl_idname = "OHOS_PT_tools"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "今朝3D"

    def draw(self, context):
        _ops(self.layout, context, True)
        shortcut = _tools_shortcut(context)
        if shortcut:
            self.layout.label(text="今朝3D 建模 · " + shortcut)
        self.layout.label(text="今朝3D " + VERSION + " · 引擎 " + bpy.app.version_string)


def _header(self, context):
    self.layout.menu("OHOS_MT_tools", text="今朝3D")


def _bind_key():
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name='3D View', space_type='VIEW_3D')
        key = km.keymap_items.new('wm.call_menu', 'J', 'PRESS', ctrl=True, alt=True)
        key.properties.name = "OHOS_MT_tools"
        _keymap.append((km, key))


_CLASSES = (OHOS_OT_snapshot, OHOS_OT_open_copy, OHOS_OT_mesh_mode,
            OHOS_MT_projects, OHOS_MT_tools, OHOS_PT_tools)


def register():
    global _hook, _last_mode
    if _registered:
        return
    _last_mode = None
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
