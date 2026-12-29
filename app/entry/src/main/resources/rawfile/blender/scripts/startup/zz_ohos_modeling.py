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
    "version": (0, 4, 10),
    "blender": (4, 3, 0),
    "location": "View3D > Sidebar > 今朝3D",
    "category": "3D View",
}
VERSION = "0.4.10"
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
        return context.mode == 'OBJECT' and context.collection is not None and context.collection.is_editable

    def execute(self, context):
        # An inherited selection lock makes select_set(True) silently fail.
        # Check once per operation, before allocating IDs or changing selection.
        local_collections = getattr(context.space_data, 'use_local_collections', False)
        pending = [context.view_layer.layer_collection]
        while pending:
            layer = pending.pop()
            # The viewport can hide an ancestor independently of the view layer.
            if layer.exclude or layer.collection.hide_select or (local_collections and not layer.visible_get()):
                continue
            if layer.collection == context.collection and layer.is_visible:
                break
            pending.extend(layer.children)
        else:
            self.report({'WARNING'}, "Choose a visible collection that allows selection")
            return {'CANCELLED'}
        # Include type-filtered and local-view exclusions, as native mesh add does.
        # Reading active first synchronizes the view layer before iterating its bases.
        layer_objects = context.view_layer.objects
        _ = layer_objects.active
        previous = tuple(layer_objects.selected)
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
        # Initialize the new base in sibling layers while the object is unselected.
        for sibling in context.scene.view_layers:
            if sibling != context.view_layer:
                _ = sibling.objects.active
        obj.location = context.scene.cursor.location
        for other in previous:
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


# SPDX-License-Identifier: GPL-3.0-or-later
# Edit selection -> native sculpt mask. Hidden vertices preserve their exact weights.
def _mask_object044(context):
    ob = context.edit_object
    if (context.mode != 'EDIT_MESH' or ob is None or ob.type != 'MESH'
            or len(context.objects_in_mode) != 1 or not ob.is_editable or ob.library
            or ob.override_library or ob.data.users != 1 or ob.data.library
            or not ob.data.is_editable or ob.data.override_library):
        raise ValueError("请仅编辑一个本地单用户网格")
    if any(mod.type == 'MULTIRES' for mod in ob.modifiers):
        raise ValueError("多级精度网格请使用雕刻模式的遮罩工具")
    return ob


def _mask_apply044(context, action, strength):
    import bmesh
    from array import array
    from math import isfinite
    mesh = _mask_object044(context).data
    if action not in {'REPLACE','ADD','SUBTRACT','INVERT','CLEAR'} or not 0.0 <= strength <= 1.0:
        raise ValueError("遮罩操作或权重无效")
    key = '.sculpt_mask'
    bm = bmesh.from_edit_mesh(mesh)
    weights = bm.verts.layers.float
    layer = weights.get(key)
    attr = mesh.attributes.get(key)
    if attr and (attr.domain != 'POINT' or attr.data_type != 'FLOAT' or layer is None):
        raise ValueError("当前网格的雕刻遮罩格式不受支持")
    selected = 0
    changes = 0
    before, after = array('f'), array('f')
    for vert in bm.verts:
        old = vert[layer] if layer is not None else 0.0
        if not isfinite(old) or not 0.0 <= old <= 1.0:
            raise ValueError("已有遮罩权重无效，未写入")
        value = old
        if not vert.hide:
            selected += int(vert.select)
            if action == 'CLEAR':
                value = 0.0
            elif action == 'INVERT':
                value = 1.0 - old
            elif action == 'REPLACE':
                value = strength if vert.select else 0.0
            elif vert.select:
                value = min(1.0, old + strength) if action == 'ADD' else max(0.0, old - strength)
        before.append(old)
        after.append(value)
        changes += int(before[-1] != after[-1])
    if not selected and action in {'REPLACE','ADD','SUBTRACT'}:
        raise ValueError("请先选择可见顶点")
    if not changes:
        return 0
    created = layer is None
    if created:
        layer = weights.new(key)
    try:
        if layer.name != key or len(bm.verts) != len(after):
            raise ValueError("遮罩属性不可用")
        for vert, old, value in zip(bm.verts, before, after):
            if value != old:
                vert[layer] = value
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    except Exception:
        if created:
            weights.remove(layer)
        else:
            for vert, value in zip(bm.verts, before):
                vert[layer] = value
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        raise
    return changes


class MESH_OT_jinzhao_sculpt_mask044(bpy.types.Operator):
    bl_idname = 'mesh.jinzhao_sculpt_mask044'
    bl_label = "今朝3D · 雕刻遮罩"
    bl_description = "从编辑选择生成或修改雕刻遮罩，隐藏顶点保持原权重。遮罩越强，雕刻影响越小"
    bl_options = {'REGISTER', 'UNDO'}
    action: bpy.props.EnumProperty(name="操作", items=(
        ('REPLACE', "从选区创建", "保护已选顶点，清除其他可见顶点上的遮罩"),
        ('ADD', "增强选区", "为已选顶点增加遮罩权重"),
        ('SUBTRACT', "减弱选区", "为已选顶点减少遮罩权重"),
        ('INVERT', "反转可见遮罩", "对可见顶点取反"),
        ('CLEAR', "清除可见遮罩", "移除可见顶点的遮罩效果")),
        default='REPLACE', options={'SKIP_SAVE'})
    strength: bpy.props.FloatProperty(name="权重", min=0.0, max=1.0, default=1.0, subtype='FACTOR',
                                      options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH'

    def draw(self, context):
        self.layout.prop(self, 'action')
        if self.action not in {'INVERT','CLEAR'}:
            self.layout.prop(self, 'strength')

    def execute(self, context):
        try:
            count = _mask_apply044(context, self.action, self.strength)
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if not count:
            self.report({'INFO'}, "遮罩未发生变化")
            return {'CANCELLED'}
        self.report({'INFO'}, "已更新 %d 个顶点，请切换至雕刻模式查看" % count)
        return {'FINISHED'}


class OHOS_MT_sculpt_mask044(bpy.types.Menu):
    bl_idname = 'OHOS_MT_sculpt_mask044'
    bl_label = "雕刻遮罩"

    def draw(self, context):
        for key, title in (('REPLACE', "从选区创建"), ('ADD', "增强选区"),
                           ('SUBTRACT', "减弱选区"), ('INVERT', "反转可见遮罩"),
                           ('CLEAR', "清除可见遮罩")):
            self.layout.operator('mesh.jinzhao_sculpt_mask044', text=title).action = key


# SPDX-License-Identifier: GPL-3.0-or-later
# Manual retopology. Add a live deformer to the active mesh only.
def _retopo_pair044(context):
    from math import isfinite
    if context.mode != 'OBJECT':
        raise ValueError("请先切换到物体模式")
    layer = context.view_layer
    low = layer.objects.active
    selected = tuple(layer.objects.selected)
    if (len(selected) != 2 or low is None or low != context.active_object or
            low not in selected or set(context.selected_objects) != set(selected)):
        raise ValueError("只选两个可见网格，先选参考高模，最后选活动低模。请检查隐藏选择")
    high = next(obj for obj in selected if obj != low)
    space = context.space_data
    if getattr(space, 'type', '') != 'VIEW_3D':
        space = None
        if context.screen and any(a.type == 'VIEW_3D' and a.spaces.active.local_view
                                  for a in context.screen.areas):
            raise ValueError("请在对应的局部视图中操作")
    selectable = set(context.selectable_objects)
    for obj in (low, high):
        if (obj.type != 'MESH' or obj.mode != 'OBJECT' or obj.is_missing or
                not obj.data or obj.data.is_missing):
            raise ValueError("请选择两个有效网格")
        visible = (obj.visible_get(view_layer=layer, viewport=space) if space else
                   obj.visible_get(view_layer=layer))
        if not visible or obj.hide_select or obj not in selectable:
            raise ValueError("两个网格均需可见且可选")
        det = obj.matrix_world.to_3x3().determinant()
        if not det or not isfinite(det) or not all(isfinite(v) for row in obj.matrix_world for v in row):
            raise ValueError("请检查网格变换与零缩放")
    if any(x.library or x.override_library or not x.is_editable for x in (low, low.data)):
        raise ValueError("请将可编辑的本地低模设为活动物体")
    if low.data == high.data or low.data.users != 1:
        raise ValueError("低模需要独立网格，请先设为单用户")
    if not low.data.vertices or not high.data.polygons:
        raise ValueError("低模需要顶点，参考高模需要曲面")
    for mod in low.modifiers:
        if mod.type == 'SHRINKWRAP' and mod.target == high:
            raise ValueError("已贴合该参考网格，请直接调整已有修改器")
        if mod.use_pin_to_last:
            raise ValueError("已有固定在末尾的修改器，请先确认修改器顺序")
    # Traverse reverse links so constraints, parent chains and modifier targets
    # on the reference cannot point back to the new modifier owner.
    users = bpy.data.user_map()
    seen, pending = {low}, [low]
    while pending:
        for owner in users.get(pending.pop(), ()):
            if owner == high:
                raise ValueError("参考高模已依赖活动低模，请先解除依赖")
            if owner not in seen:
                seen.add(owner)
                pending.append(owner)
    graph = context.evaluated_depsgraph_get()
    surface = high.evaluated_get(graph).data
    if not surface or not any(p.area > 0 and isfinite(p.area) for p in surface.polygons):
        raise ValueError("参考高模求值后没有有效曲面")
    if not low.evaluated_get(graph).data.vertices:
        raise ValueError("低模修改器求值后没有可贴合顶点")
    return low, high


def _configure_retopo044(mod, high, offset, wrap_mode):
    mod.wrap_method = 'NEAREST_SURFACEPOINT'
    mod.wrap_mode = wrap_mode
    mod.offset = offset
    mod.show_in_editmode = True
    mod.target = high
    if mod.target != high or not mod.show_viewport:
        raise ValueError("曲面贴合目标未生效")


class _RetopoUndo044(RuntimeError):
    pass


def _apply_retopo044(context, offset, wrap_mode):
    from math import isfinite
    if not isfinite(offset) or wrap_mode not in {'ON_SURFACE', 'ABOVE_SURFACE'}:
        raise ValueError("请检查贴合方式与偏移")
    low, high = _retopo_pair044(context)
    stack = low.modifiers
    before, active = tuple(stack), stack.active
    added = None
    try:
        added = stack.new(name="重拓扑贴合", type='SHRINKWRAP')
        if not added or tuple(stack) != before + (added,):
            raise ValueError("无法将贴合修改器追加到末尾")
        _configure_retopo044(added, high, offset, wrap_mode)
        if active and stack.active != active:
            stack.active = active
    except Exception:
        try:
            if added:
                stack.remove(added)
            if active and stack.active != active:
                stack.active = active
            if tuple(stack) != before or stack.active != active:
                raise RuntimeError("修改器状态未恢复")
        except Exception as exc:
            raise _RetopoUndo044("无法完整恢复修改器，请撤销并检查低模") from exc
        raise
    return high.name


class OBJECT_OT_jinzhao_retopo044(bpy.types.Operator):
    bl_idname = 'object.jinzhao_retopo044'
    bl_label = "今朝3D · 重拓扑贴合"
    bl_description = "先选参考高模，最后选活动低模。为低模添加可调的曲面贴合修改器，保留原有拓扑"
    bl_options = {'REGISTER', 'UNDO'}
    offset: bpy.props.FloatProperty(name="偏移", default=0.0, soft_min=-0.1, soft_max=0.1,
                                    subtype='DISTANCE', unit='LENGTH', options={'SKIP_SAVE'})
    wrap_mode: bpy.props.EnumProperty(name="贴合方式", items=(
        ('ON_SURFACE', "贴近表面", "沿最近点方向保留偏移"),
        ('ABOVE_SURFACE', "沿表面法线", "沿参考表面法线偏移")),
        default='ON_SURFACE', options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        try:
            target = _apply_retopo044(context, self.offset, self.wrap_mode)
        except _RetopoUndo044 as exc:
            self.report({'WARNING'}, str(exc))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "已添加重拓扑贴合，参考网格为 " + target)
        return {'FINISHED'}


# Keep the Essentials library and asset identifiers untranslated.
_BRUSHES044 = {
    'DRAW': ('SCULPT', '绘制', 'Draw'),
    'SMOOTH': ('SCULPT', '平滑', 'Smooth'),
    'GRAB': ('SCULPT', '抓取', 'Grab'),
    'CLAY': ('SCULPT', '黏土条', 'Clay Strips'),
    'HARD': ('PAINT_TEXTURE', '硬笔', 'Paint Hard'),
    'SOFT': ('PAINT_TEXTURE', '软笔', 'Paint Soft'),
    'BLUR': ('PAINT_TEXTURE', '模糊', 'Blur'),
    'SMEAR': ('PAINT_TEXTURE', '涂抹', 'Smear'),
}


def _brush_id044(mode, name):
    kind = 'sculpt' if mode == 'SCULPT' else 'texture'
    return 'brushes/essentials_brushes-mesh_' + kind + '.blend/Brush/' + name


def _brush_current044(paint, mode, name):
    brush = paint.brush
    ref = paint.brush_asset_reference
    return bool(brush and not brush.is_missing and brush.name == name and
                ref and ref.asset_library_type == 'ESSENTIALS' and
                ref.relative_asset_identifier.replace('\\', '/') == _brush_id044(mode, name))


def _brush_paint044(context, mode):
    obj = context.active_object
    expected = 'SCULPT' if mode == 'SCULPT' else 'TEXTURE_PAINT'
    if not obj or obj.type != 'MESH' or context.mode != mode or obj.mode != expected:
        raise ValueError("请先对网格进入雕刻模式" if mode == 'SCULPT' else "请先对网格进入纹理绘制模式")
    if not obj.is_editable or not obj.data.is_editable or not obj.visible_get(viewport=context.space_data):
        raise ValueError("请使用当前视图中可见且可编辑的网格")
    if mode == 'SCULPT':
        return context.tool_settings.sculpt
    paint = context.tool_settings.image_paint
    if not obj.data.uv_layers.active or paint.missing_uvs:
        raise ValueError("缺少 UV，请先为网格展开 UV")
    if paint.missing_stencil:
        raise ValueError("缺少模板图像，请先设置模板或关闭模板遮罩")
    if paint.mode == 'IMAGE':
        canvas = paint.canvas
    else:
        mat = obj.active_material
        if not mat or paint.missing_materials:
            raise ValueError("缺少活动材质，请先为网格添加带图像的材质")
        images = mat.texture_paint_images
        index = mat.paint_active_slot
        canvas = images[index] if 0 <= index < len(images) else None
    if not canvas or paint.missing_texture or not paint.detect_data():
        raise ValueError("缺少绘制画布，请选择图像或可绘制的材质槽")
    if canvas.is_missing or not canvas.is_editable or min(canvas.size) <= 0:
        raise ValueError("画布不可用，请检查图像文件和编辑权限")
    return paint


class OHOS_OT_brush044(bpy.types.Operator):
    bl_idname = 'ohos.brush044'
    bl_label = "选择常用笔刷"
    bl_description = "从内置资产选择笔刷，不执行笔触或修改图像"

    key: bpy.props.EnumProperty(
        items=[(key, title, name) for key, (_, title, name) in _BRUSHES044.items()],
        options={'SKIP_SAVE'})

    def execute(self, context):
        mode, title, name = _BRUSHES044[self.key]
        try:
            if not context.area or context.area.type != 'VIEW_3D':
                raise ValueError("请在 3D 视图中选择笔刷")
            region = next((r for r in context.area.regions if r.type == 'WINDOW'), None)
            if not region:
                raise ValueError("3D 视图尚未就绪")
            with context.temp_override(area=context.area, region=region):
                paint = _brush_paint044(context, mode)
                if not paint or not bpy.ops.brush.asset_activate.poll():
                    raise ValueError("笔刷工具尚未就绪，请稍后重试")
                identifier = _brush_id044(mode, name)
                root = bpy.utils.system_resource('DATAFILES', path='assets')
                if not root or not os.path.isfile(os.path.join(root, identifier.split('/Brush/')[0])):
                    raise ValueError("缺少内置笔刷库，请检查应用资源")
                result = bpy.ops.brush.asset_activate(
                    'EXEC_DEFAULT', asset_library_type='ESSENTIALS',
                    relative_asset_identifier=identifier)
                if result != {'FINISHED'} or not _brush_current044(paint, mode, name):
                    raise ValueError("未能确认选中笔刷，请等待内置资产加载后重试")
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        except (AttributeError, IndexError, OSError, ReferenceError, RuntimeError, TypeError):
            self.report({'WARNING'}, "笔刷或画布尚未就绪，请检查内置资产和绘制目标后重试")
            return {'CANCELLED'}
        self.report({'INFO'}, "已选中笔刷 " + title + " · " + name)
        return {'FINISHED'}


class OHOS_MT_brush044(bpy.types.Menu):
    bl_idname = 'OHOS_MT_brush044'
    bl_label = "常用笔刷"

    def draw(self, context):
        mode = context.mode
        if mode not in {'SCULPT', 'PAINT_TEXTURE'}:
            self.layout.label(text="请进入雕刻或纹理绘制模式")
            return
        paint = context.tool_settings.sculpt if mode == 'SCULPT' else context.tool_settings.image_paint
        self.layout.operator_context = 'EXEC_REGION_WIN'
        for key, (target, title, name) in _BRUSHES044.items():
            if target == mode:
                current = paint and _brush_current044(paint, mode, name)
                self.layout.operator('ohos.brush044', text=title + ' · ' + name, translate=False,
                                     icon='CHECKMARK' if current else 'NONE').key = key


# SPDX-License-Identifier: GPL-2.0-or-later
def _pencil_paths047(pairs):
    """Split at branch points. A loose chain or simple cycle is one editable stroke."""
    from collections import defaultdict
    graph = defaultdict(list)
    for key, (a, b) in enumerate(pairs):
        graph[a].append((key, b))
        graph[b].append((key, a))
    used = set()
    for cycles in (False, True):
        for start, incident in graph.items():
            if (len(incident) == 2) != cycles:
                continue
            for key, dest in incident:
                if key in used:
                    continue
                path = [start]
                while key not in used:
                    used.add(key)
                    path.append(dest)
                    if dest == start or len(graph[dest]) != 2:
                        break
                    first, second = graph[dest]
                    key, dest = first if first[0] != key else second
                closed = path[0] == path[-1]
                if closed:
                    path.pop()
                if len(path) < (3 if closed else 2):
                    raise ValueError("源网格包含重复边")
                yield path, closed


def _pencil_lines047(context, shape, size, segments):
    import math
    if context.mode == 'EDIT_MESH' and shape != 'EDGES':
        raise ValueError("请在物体模式创建基础线稿")
    if shape in {'CIRCLE', 'BOX'}:
        origin = context.scene.cursor.location.copy()
        if shape == 'CIRCLE':
            pts = [(size * math.cos(i * math.tau / segments), 0.0,
                    size * math.sin(i * math.tau / segments)) for i in range(segments)]
            return origin, [(pts, True)]
        pts = [(x, y, z) for x in (-size, size) for y in (-size, size) for z in (-size, size)]
        lines = [([pts[k], pts[k ^ bit]], False) for bit in (1, 2, 4)
                 for k in range(8) if not (k & bit)]
        return origin, lines
    src = context.active_object
    if not src or src.type != 'MESH' or not src.visible_get():
        raise ValueError("请激活一个可见网格")
    coords, pairs = {}, []
    linear = src.matrix_world.to_3x3()
    if context.mode == 'EDIT_MESH':
        import bmesh
        if len(context.objects_in_mode) != 1:
            raise ValueError("请只编辑一个网格")
        bm = bmesh.from_edit_mesh(src.data)
        edges = (e.verts for e in bm.edges if e.select and not e.hide)
    else:
        verts = src.data.vertices
        edges = ((verts[e.vertices[0]], verts[e.vertices[1]]) for e in src.data.edges if not e.hide)
    for a, b in edges:
        if a.hide or b.hide:
            continue
        if len(pairs) >= 32768:
            raise ValueError("一次最多转绘 32768 条边，请减少选择")
        for v in (a, b):
            if v not in coords:
                coords[v] = linear @ v.co
        if (coords[a] - coords[b]).length_squared == 0.0:
            raise ValueError("选边包含重合端点，请先清理网格或缩放")
        pairs.append((a, b))
    if not pairs:
        raise ValueError("没有可转绘的可见边，编辑模式请先选择边")
    return src.matrix_world.translation, [([coords[v] for v in path], closed)
                                          for path, closed in _pencil_paths047(pairs)]


def _pencil_draw047(gp, mat, frame, lines, radius, color):
    bpy.data.materials.create_gpencil_data(mat)
    ink = mat.grease_pencil
    ink.show_stroke, ink.show_fill = True, False
    ink.color = (*color, 1.0)
    mat.diffuse_color = ink.color
    gp.materials.append(mat)
    layer = gp.layers.new("线稿", set_active=True)
    drawing = layer.frames.new(frame).drawing
    sizes = [len(points) for points, cyclic in lines]
    drawing.add_strokes(sizes)
    attrs = drawing.attributes
    def set_attr(key, kind, domain, prop, data):
        attr = attrs.get(key)
        if attr is None:
            attr = attrs.new(key, kind, domain)
        if attr.domain != domain or attr.data_type != kind:
            raise ValueError("无法创建笔画属性 " + key)
        attr.data.foreach_set(prop, data)
    count = sum(sizes)
    set_attr("position", 'FLOAT_VECTOR', 'POINT', 'vector',
             [x for points, closed in lines for p in points for x in p])
    set_attr("radius", 'FLOAT', 'POINT', 'value', [radius] * count)
    set_attr("opacity", 'FLOAT', 'POINT', 'value', [1.0] * count)
    set_attr("cyclic", 'BOOLEAN', 'CURVE', 'value', [closed for points, closed in lines])
    drawing.tag_positions_changed()
    gp.update_tag()
    if len(drawing.strokes) != len(lines) or len(attrs["position"].data) != count:
        raise ValueError("笔画点数不完整")


def _pencil_link047(context, collection, obj):
    collection.objects.link(obj)
    context.view_layer.update()
    space = context.space_data
    viewport = space if space and space.type == 'VIEW_3D' else None
    if not obj.visible_get(view_layer=context.view_layer, viewport=viewport):
        raise ValueError("当前集合或视图隐藏了线稿，请检查显示设置")


class OBJECT_OT_jinzhao_pencil047(bpy.types.Operator):
    bl_idname = 'object.jinzhao_pencil047'
    bl_label = "创建蜡笔线稿"
    bl_description = "在当前帧创建独立可编辑蜡笔对象，保留原选区。转绘使用基础网格，不含修改器"
    bl_options = {'REGISTER', 'UNDO'}

    shape: bpy.props.EnumProperty(name="来源", items=(
        ('CIRCLE', "圆", "以游标为圆心，在 XZ 平面创建圆形线稿"),
        ('BOX', "立方体线框", "以游标为中心创建十二条棱"),
        ('EDGES', "网格边", "物体模式取活动网格可见边，编辑模式仅取可见选边"),
    ), default='CIRCLE')
    size: bpy.props.FloatProperty(name="半径或半边长", subtype='DISTANCE', default=1.0, min=0.0001, max=100000.0)
    segments: bpy.props.IntProperty(name="圆周点数", default=64, min=3, max=1024)
    radius: bpy.props.FloatProperty(name="笔触半径", subtype='DISTANCE', default=0.012, min=0.00001, max=10.0)
    color: bpy.props.FloatVectorProperty(name="笔触颜色", subtype='COLOR', size=3,
                                        default=(1.0, 0.24, 0.035), min=0.0, max=1.0)

    @classmethod
    def poll(cls, context):
        return context.mode in {'OBJECT', 'EDIT_MESH'} and context.scene is not None

    def draw(self, context):
        col = self.layout
        if context.mode == 'OBJECT':
            col.prop(self, "shape")
        if self.shape != 'EDGES':
            col.prop(self, "size")
        if self.shape == 'CIRCLE':
            col.prop(self, "segments")
        col.prop(self, "radius")
        col.prop(self, "color")

    def execute(self, context):
        import math
        obj = gp = mat = store = None
        try:
            target = context.view_layer.active_layer_collection
            coll = target.collection
            space = context.space_data
            if not target.is_visible or not coll.is_editable or coll.override_library or coll.hide_select:
                raise ValueError("请激活一个可见、可选且可写的本地集合")
            if space and space.type == 'VIEW_3D' and space.local_view:
                raise ValueError("请先退出局部视图")
            origin, lines = _pencil_lines047(context, self.shape, self.size, self.segments)
            if not (all(map(math.isfinite, (*origin, self.radius, *self.color)))
                    and all(math.isfinite(x) for pts, cy in lines for p in pts for x in p)):
                raise ValueError("线稿包含无效的坐标或颜色")
            # In 4.5, grease_pencils is annotation data. The v3 collection moved in 5.0.
            store = bpy.data.grease_pencils_v3 if bpy.app.version < (5, 0, 0) else bpy.data.grease_pencils
            name = {'CIRCLE': "蜡笔圆", 'BOX': "蜡笔线框", 'EDGES': "蜡笔转绘"}[self.shape]
            gp = store.new(name)
            mat = bpy.data.materials.new("线稿笔触")
            _pencil_draw047(gp, mat, context.scene.frame_current, lines, self.radius, self.color)
            obj = bpy.data.objects.new(name, gp)
            obj.location = origin
            obj.show_in_front = self.shape == 'EDGES'
            _pencil_link047(context, coll, obj)
        except Exception as ex:
            errors = []
            for item, ids in ((obj, bpy.data.objects), (gp, store), (mat, bpy.data.materials)):
                if item is not None:
                    try:
                        ids.remove(item, do_unlink=True)
                    except Exception as cleanup:
                        errors.append(str(cleanup))
            if errors:
                self.report({'ERROR'}, "线稿未完成，清理失败，请撤销：" + " / ".join(errors))
                return {'FINISHED'}
            self.report({'WARNING'}, "未创建线稿：" + str(ex))
            return {'CANCELLED'}
        self.report({'INFO'}, f"已创建 {obj.name} · {len(lines)} 笔。选中线稿后按 Tab 编辑")
        return {'FINISHED'}


class OHOS_MT_pencil047(bpy.types.Menu):
    bl_label = "蜡笔线稿"
    bl_idname = "OHOS_MT_pencil047"

    def draw(self, context):
        layout = self.layout
        if context.mode == 'OBJECT':
            layout.operator("object.jinzhao_pencil047", text="游标处画圆").shape = 'CIRCLE'
            layout.operator("object.jinzhao_pencil047", text="游标处画立方体线框").shape = 'BOX'
            if context.active_object and context.active_object.type == 'MESH':
                layout.operator("object.jinzhao_pencil047", text="活动网格可见边转绘").shape = 'EDGES'
        elif context.mode == 'EDIT_MESH':
            layout.operator("object.jinzhao_pencil047", text="选边转绘为蜡笔笔画").shape = 'EDGES'


# SPDX-License-Identifier: GPL-2.0-or-later
# A new, in-memory demonstration. Do not bake or touch the source world's cache here.
def _rigid_ready048(context):
    win, scene, wm = context.window, context.scene, context.window_manager
    if (not win or not scene or not wm or wm.is_interface_locked or not context.screen
            or win.scene != scene or win.view_layer != context.view_layer or win.parent
            or any(other.parent == win for other in wm.windows)
            or context.mode != 'OBJECT' or not scene.is_editable or scene.library or scene.override_library
            or context.screen.is_animation_playing
            or any(bpy.app.is_job_running(job) for job in ('RENDER', 'OBJECT_BAKE', 'COMPOSITE'))):
        return False
    if scene.rigidbody_world and scene.rigidbody_world.point_cache.is_baking:
        return False
    return not any(area.type == 'VIEW_3D' and area.spaces.active.local_view
                   for area in context.screen.areas)


def _rigid_bullet048():
    return bool(getattr(bpy.app.build_options, 'bullet', False))


def _rigid_switch048(win, scene, layer):
    if win.scene != scene:
        win.scene = scene
    if win.view_layer != layer:
        win.view_layer = layer
    if win.scene != scene or win.view_layer != layer:
        raise RuntimeError("无法切换场景或视图层")


def _rigid_body048(context, demo, layer, obj, role, shape, bounce):
    # Override all object bindings. Merely overriding the scene leaves the previous active object.
    with context.temp_override(scene=demo, view_layer=layer, object=obj, active_object=obj,
                               selected_objects=[obj], selected_editable_objects=[obj]):
        op = bpy.ops.rigidbody.object_add
        if (context.scene != demo or context.active_object != obj or context.object != obj
                or not op.poll() or op('EXEC_DEFAULT', False, type=role) != {'FINISHED'}):
            raise RuntimeError("无法为示例物体添加刚体")
    body = obj.rigid_body
    if not body or body.type != role or obj.name not in demo.rigidbody_world.collection.objects:
        raise RuntimeError("刚体未加入独立模拟集合")
    body.collision_shape = shape
    body.friction = 0.65
    body.restitution = bounce


def _rigid_build048(context, demo, owned):
    import bmesh
    from mathutils import Vector

    def fresh(pool, *args):
        item = pool.new(*args)
        owned.append((pool, item))
        return item

    def link(name, data, where):
        obj = fresh(bpy.data.objects, name, data)
        demo.collection.objects.link(obj)
        obj.location = where
        return obj

    def aim(obj):
        obj.rotation_euler = (Vector((0, 0, 1.55)) - obj.location).to_track_quat('-Z', 'Y').to_euler()
        obj.hide_viewport = True

    demo.frame_start, demo.frame_end = 1, 120
    demo.render.fps = 24
    # Only prime the new scene. Blender leaves its output linear role unset until the first override.
    fmt = demo.render.image_settings
    fmt.color_management = 'OVERRIDE'
    fmt.color_management = 'FOLLOW_SCENE'
    if not fmt.linear_colorspace_settings.name:
        raise RuntimeError("示例场景的输出色彩空间未就绪")
    demo.render.resolution_x, demo.render.resolution_y = 960, 720
    demo.render.resolution_percentage = 100
    demo.render.filepath = ""
    demo.use_gravity = True
    demo.gravity = (0, 0, -9.81)
    layer = demo.view_layers[0]
    with context.temp_override(scene=demo, view_layer=layer):
        if bpy.ops.rigidbody.world_add('EXEC_DEFAULT', False) != {'FINISHED'}:
            raise RuntimeError("无法创建独立的刚体世界")
    world = demo.rigidbody_world
    if not world or world.collection:
        raise RuntimeError("无法初始化独立刚体集合")
    world.collection = fresh(bpy.data.collections, "刚体示例 · 碰撞体")
    world.substeps_per_frame, world.solver_iterations = 12, 20
    cache = world.point_cache
    if cache.is_baked or cache.is_baking or cache.use_disk_cache or cache.use_external or cache.filepath:
        raise RuntimeError("无法使用独立内存缓存")
    cache.frame_start, cache.frame_end = demo.frame_start, demo.frame_end

    def solid(name, where, size, rgb, role, bounce, yaw=0.0):
        ball = len(size) == 1
        mat = fresh(bpy.data.materials, name)
        mat.diffuse_color = (*rgb, 1.0)
        mat.roughness = 0.32 if ball else 0.56
        if not mat.node_tree:
            mat.use_nodes = True
        shader = next(node for node in mat.node_tree.nodes if node.type == 'BSDF_PRINCIPLED')
        shader.inputs["Base Color"].default_value = mat.diffuse_color
        shader.inputs["Roughness"].default_value = mat.roughness
        mesh = fresh(bpy.data.meshes, name)
        mesh.materials.append(mat)
        bm = bmesh.new()
        try:
            if ball:
                bmesh.ops.create_icosphere(bm, subdivisions=4, radius=size[0])
                for face in bm.faces:
                    face.smooth = True
            else:
                bmesh.ops.create_cube(bm, size=1.0)
                bmesh.ops.scale(bm, verts=bm.verts[:], vec=size)
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.update()
        obj = link(name, mesh, where)
        if not ball:
            obj.rotation_euler.z = yaw
            bevel = obj.modifiers.new("边缘圆角", 'BEVEL')
            bevel.width, bevel.segments = 0.045, 3
        layer.objects.active = obj
        _rigid_body048(context, demo, layer, obj, role, 'SPHERE' if ball else 'BOX', bounce)
        return obj

    solid("石板地台", (0, 0, -0.2), (8, 6, 0.4), (0.09, 0.13, 0.19), 'PASSIVE', 0.90)
    colors = [(0.025, 0.28, 0.36), (0.06, 0.57, 0.52), (0.98, 0.68, 0.24)]
    for i, color in enumerate(colors):
        solid("落块 " + str(i + 1), (-1.15, 0, (0.6, 1.8, 3.3)[i]), (2.1, 1.65, 0.56),
              color, 'ACTIVE', 0.08, (0.0, 0.15, -0.12)[i])
    ball = solid("弹跳球", (1.35, 0, 4.3), (0.65,), (0.93, 0.13, 0.035), 'ACTIVE', 0.94)
    if len(world.collection.objects) != 5 or not world.enabled:
        raise RuntimeError("刚体配置不完整")

    demo.world = fresh(bpy.data.worlds, "刚体示例 · 环境")
    demo.world.color = (0.16, 0.18, 0.21)
    camera = link("刚体示例 · 相机", fresh(bpy.data.cameras, "刚体相机"), (7, -12, 8.6))
    camera.data.lens = 43
    aim(camera)
    demo.camera = camera
    for name, location, strength in (("柔光", (-3, -4, 7), 1050), ("轮廓光", (3, 3, 6), 830)):
        data = fresh(bpy.data.lights, name, 'AREA')
        data.energy, data.shape, data.size = strength, 'DISK', 4
        aim(link(name, data, location))
    layer.objects.active = ball
    ball.select_set(True, view_layer=layer)
    return layer


class SCENE_OT_jinzhao_rigid048(bpy.types.Operator):
    bl_idname = "scene.jinzhao_rigid048"
    bl_label = "刚体示例"
    bl_description = "在新场景中模拟落块和弹跳球。保留当前场景，不自动保存或烘焙"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return _rigid_ready048(context) and "_jinzhao_demo048" not in context.scene

    def execute(self, context):
        if not _rigid_bullet048():
            self.report({'WARNING'}, "当前构建未启用 Bullet 刚体物理，未创建示例")
            return {'CANCELLED'}
        if not self.poll(context):
            return {'CANCELLED'}
        win = context.window
        original, previous = win.scene, win.view_layer
        demo, owned = None, []
        try:
            demo = bpy.data.scenes.new("刚体示例")
            demo["_jinzhao_demo048"] = "rigid"
            demo["_jinzhao_scene048"] = original
            demo["_jinzhao_layer048"] = previous.name
            layer = _rigid_build048(context, demo, owned)
            if win.scene != original or win.view_layer != previous:
                raise RuntimeError("原场景已发生切换")
            _rigid_switch048(win, demo, layer)
        except Exception as exc:
            errors = []
            try:
                _rigid_switch048(win, original, previous)
                if demo:
                    bpy.data.scenes.remove(demo)
            except Exception as error:
                errors.append(str(error))
            if not errors:
                # Drop the physics collection before removing the objects it owns.
                order = sorted(reversed(owned), key=lambda pair: not isinstance(pair[1], bpy.types.Collection))
                for pool, item in order:
                    try:
                        if item.users:
                            errors.append(item.name)
                        else:
                            pool.remove(item, do_unlink=False)
                    except Exception as error:
                        errors.append(str(error))
            if errors:
                self.report({'ERROR'}, "刚体场景清理未完成，请撤销：" + " / ".join(errors))
                return {'FINISHED'}
            self.report({'WARNING'}, "未创建刚体示例：" + str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "已创建刚体场景，播放第 1 至 120 帧查看碰撞。暂停后可返回原场景")
        return {'FINISHED'}


class SCENE_OT_jinzhao_restore_rigid048(bpy.types.Operator):
    bl_idname = "scene.jinzhao_restore_rigid048"
    bl_label = "返回原场景"
    bl_description = "切回原场景和视图层，保留刚体示例与其缓存"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return _rigid_ready048(context) and context.scene.get("_jinzhao_demo048") == "rigid"

    def execute(self, context):
        win = context.window
        demo, layer = win.scene, win.view_layer
        original = demo.get("_jinzhao_scene048")
        name = demo.get("_jinzhao_layer048")
        if (not isinstance(original, bpy.types.Scene) or original == demo or original.is_missing
                or not isinstance(name, str) or not original.view_layers.get(name)):
            self.report({'WARNING'}, "原场景或视图层已变化，请从场景列表手动切换")
            return {'CANCELLED'}
        try:
            _rigid_switch048(win, original, original.view_layers[name])
        except Exception:
            _rigid_switch048(win, demo, layer)
            self.report({'WARNING'}, "无法返回原场景，请从场景列表手动切换")
            return {'CANCELLED'}
        return {'FINISHED'}


def _rigid_menu048(layout, context):
    if context.mode == 'OBJECT':
        if "_jinzhao_demo048" not in context.scene:
            layout.operator("scene.jinzhao_rigid048", icon='PHYSICS')
        elif context.scene.get("_jinzhao_demo048") == "rigid":
            layout.operator("scene.jinzhao_restore_rigid048", icon='SCENE_DATA')


# SPDX-License-Identifier: GPL-2.0-or-later
# An independent scene. No point-cache operators are run during creation or return.
def _cloth_can_switch048(context):
    window = context.window
    scene = context.scene
    wm = context.window_manager
    if (not window or not scene or not wm or wm.is_interface_locked
            or window.scene != scene or window.view_layer != context.view_layer
            or context.mode != 'OBJECT' or not scene.is_editable or scene.library or scene.override_library
            or not context.screen or context.screen.is_animation_playing
            or any(bpy.app.is_job_running(job) for job in ('RENDER','OBJECT_BAKE','COMPOSITE'))):
        return False
    # WM_window_set_active_scene also switches a window's parent and children.
    if window.parent or any(w.parent == window for w in wm.windows):
        return False
    if scene.rigidbody_world and scene.rigidbody_world.point_cache.is_baking:
        return False
    return not any(area.type == 'VIEW_3D' and area.spaces.active.local_view
                   for area in context.screen.areas)


def _cloth_switch048(window, scene, layer):
    if window.scene != scene:
        window.scene = scene
    if window.view_layer != layer:
        window.view_layer = layer
    if window.scene != scene or window.view_layer != layer:
        raise RuntimeError("无法切换场景或视图层")


def _cloth_build048(demo, created):
    import bmesh
    import math
    from mathutils import Vector

    def fresh(pool, *args):
        data = pool.new(*args)
        created.append((pool, data))
        return data

    def material(name, color, roughness):
        mat = fresh(bpy.data.materials, name)
        mat.diffuse_color = (*color, 1.0)
        mat.roughness = roughness
        if not mat.node_tree:
            mat.use_nodes = True
        shader = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        shader.inputs["Base Color"].default_value = mat.diffuse_color
        shader.inputs["Roughness"].default_value = roughness
        return mat

    def link(name, data, location):
        ob = fresh(bpy.data.objects, name, data)
        ob.location = location
        demo.collection.objects.link(ob)
        return ob

    def mesh_object(name, location, mat):
        mesh = fresh(bpy.data.meshes, name)
        mesh.materials.append(mat)
        return link(name, mesh, location)

    def collision(ob):
        ob.modifiers.new("碰撞", 'COLLISION')
        ob.collision.thickness_outer = 0.025

    def aim(ob):
        ob.rotation_euler = (Vector((0, -0.12, 1.1)) - ob.location).to_track_quat('-Z', 'Y').to_euler()
        ob.hide_viewport = True

    demo.frame_start = 1
    demo.frame_end = 60
    demo.render.fps = 24
    # Only prime the new scene. Blender leaves its output linear role unset until the first override.
    fmt = demo.render.image_settings
    fmt.color_management = 'OVERRIDE'
    fmt.color_management = 'FOLLOW_SCENE'
    if not fmt.linear_colorspace_settings.name:
        raise RuntimeError("示例场景的输出色彩空间未就绪")
    demo.render.resolution_x = 960
    demo.render.resolution_y = 720
    demo.render.resolution_percentage = 100
    demo.use_gravity = True
    demo.gravity = (0.0, 0.0, -9.81)
    world = fresh(bpy.data.worlds, "布料环境")
    world.color = (0.12, 0.14, 0.18)
    demo.world = world
    teal = material("海蓝织物", (0.025, 0.30, 0.38), 0.77)
    trim = material("浅色织边", (0.68, 0.88, 0.77), 0.81)
    clay = material("陶土球", (0.86, 0.24, 0.06), 0.36)
    slate = material("石板地面", (0.105, 0.13, 0.17), 0.84)
    brass = material("悬杆", (0.67, 0.45, 0.13), 0.32)

    ground = mesh_object("地面碰撞", (0, 0, 0), slate)
    ground.data.from_pydata([(-4,-4,0),(4,-4,0),(4,4,0),(-4,4,0)], [], [(0,1,2,3)])
    ground.data.update()
    collision(ground)
    ground.hide_select = True
    sphere = mesh_object("球面碰撞", (0,-0.14,0.78), clay)
    rail = mesh_object("固定边悬杆", (0,1.35,2.14), brass)
    for ob in (sphere, rail):
        bm = bmesh.new()
        try:
            if ob == sphere:
                bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=20, radius=0.75)
            else:
                bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.045, radius2=0.045, depth=3.6)
                ob.rotation_euler.y = math.pi / 2
            bm.to_mesh(ob.data)
        finally:
            bm.free()
        for face in ob.data.polygons:
            face.use_smooth = True
        ob.data.update()
    collision(sphere)

    cloth = mesh_object("蓝布 · 固定后沿", (0,0,0), teal)
    cloth.data.materials.append(trim)
    nx, ny = 24, 26
    stride = nx + 1
    vertices = [(3.12*(i/nx-0.5), 1.35-3.38*j/ny, 2.14)
                for j in range(ny+1) for i in range(nx+1)]
    faces = []
    for j in range(ny):
        for i in range(nx):
            a = j*stride + i
            faces.append((a, a+stride, a+stride+1, a+1))
    cloth.data.from_pydata(vertices, [], faces)
    for face in cloth.data.polygons:
        j, i = divmod(face.index, nx)
        face.material_index = int(i in {0, nx-1} or j == ny-1)
        face.use_smooth = True
    cloth.data.update()
    pins = cloth.vertex_groups.new(name="固定后沿")
    pins.add(list(range(stride)), 1.0, 'REPLACE')
    sim = cloth.modifiers.new("布料", 'CLOTH')
    sim.settings.vertex_group_mass = pins.name
    sim.settings.pin_stiffness = 1.0
    sim.settings.quality = 6
    sim.settings.mass = 0.22
    sim.settings.bending_stiffness = 0.38
    sim.settings.air_damping = 2.0
    sim.collision_settings.use_collision = True
    sim.collision_settings.distance_min = 0.018
    sim.collision_settings.collision_quality = 4
    cache = sim.point_cache
    cache.frame_start = demo.frame_start
    cache.frame_end = demo.frame_end
    if (cache.use_disk_cache or cache.use_external or sim.settings.vertex_group_mass != pins.name
            or not sim.collision_settings.use_collision):
        raise RuntimeError("布料固定组、碰撞或缓存设置不可用")

    camera = link("布料相机", fresh(bpy.data.cameras, "布料相机"), (4.6,-6.6,4.7))
    camera.data.lens = 48
    aim(camera)
    demo.camera = camera
    for name, location, energy in (("暖光", (-3,-3.8,6), 720), ("轮廓光", (3,2.4,5), 560)):
        light = fresh(bpy.data.lights, name, 'AREA')
        light.energy = energy
        light.shape = 'DISK'
        light.size = 4
        if name == "暖光":
            light.color = (1.0,0.83,0.68)
        aim(link(name, light, location))
    return cloth


def _cloth_activate048(window, demo, cloth):
    layer = demo.view_layers[0]
    _cloth_switch048(window, demo, layer)
    layer.update()
    layer.objects.active = cloth
    cloth.select_set(True, view_layer=layer)
    if layer.objects.active != cloth or not cloth.select_get(view_layer=layer):
        raise RuntimeError("无法激活布料")


class SCENE_OT_jinzhao_cloth048(bpy.types.Operator):
    bl_idname = "scene.jinzhao_cloth048"
    bl_label = "布料示例"
    bl_description = "在当前工程内新增独立场景。播放时间线查看固定边布料落到球面"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return _cloth_can_switch048(context) and "_jinzhao_demo048" not in context.scene

    def execute(self, context):
        window = context.window
        original, layer = window.scene, window.view_layer
        demo = None
        created = []
        try:
            demo = bpy.data.scenes.new("布料示例")
            demo["_jinzhao_demo048"] = "cloth"
            demo["_jinzhao_scene048"] = original
            demo["_jinzhao_layer048"] = layer.name
            cloth = _cloth_build048(demo, created)
            if window.scene != original or window.view_layer != layer:
                raise RuntimeError("原场景已发生切换")
            _cloth_activate048(window, demo, cloth)
        except Exception as exc:
            errors = []
            try:
                _cloth_switch048(window, original, layer)
            except Exception as error:
                errors.append(str(error))
            if demo is not None and window.scene != demo:
                try:
                    bpy.data.scenes.remove(demo, do_unlink=True)
                except Exception as error:
                    errors.append(str(error))
                for pool, data in reversed(created):
                    try:
                        if data.users:
                            errors.append(data.name)
                        else:
                            pool.remove(data, do_unlink=False)
                    except Exception as error:
                        errors.append(str(error))
            if errors:
                self.report({'ERROR'}, "布料场景清理未完成，请撤销：" + " / ".join(errors))
                return {'FINISHED'}
            self.report({'WARNING'}, "未创建布料场景：" + str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "已创建布料场景，播放第 1 至 60 帧查看效果。暂停后可返回原场景")
        return {'FINISHED'}


class SCENE_OT_jinzhao_restore_cloth048(bpy.types.Operator):
    bl_idname = "scene.jinzhao_restore_cloth048"
    bl_label = "返回原场景"
    bl_description = "切回原场景与视图层，保留布料示例及其修改"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return _cloth_can_switch048(context) and context.scene.get("_jinzhao_demo048") == "cloth"

    def execute(self, context):
        window = context.window
        demo, current = window.scene, window.view_layer
        original = demo.get("_jinzhao_scene048")
        name = demo.get("_jinzhao_layer048")
        if (not isinstance(original,bpy.types.Scene) or original == demo or original.is_missing
                or not isinstance(name,str) or not original.view_layers.get(name)):
            self.report({'WARNING'}, "原场景或视图层已变化，请从场景列表手动切换")
            return {'CANCELLED'}
        try:
            _cloth_switch048(window, original, original.view_layers[name])
        except Exception:
            _cloth_switch048(window, demo, current)
            self.report({'WARNING'}, "无法返回原场景，请从场景列表手动切换")
            return {'CANCELLED'}
        return {'FINISHED'}


def _cloth_menu048(layout, context):
    if context.mode == 'OBJECT':
        if "_jinzhao_demo048" not in context.scene:
            layout.operator("scene.jinzhao_cloth048", icon='MOD_CLOTH')
        elif context.scene.get("_jinzhao_demo048") == "cloth":
            layout.operator("scene.jinzhao_restore_cloth048", icon='SCENE_DATA')


# SPDX-License-Identifier: GPL-2.0-or-later
# A single skinned mesh, not a set of rigid objects following individual bones.
_RIG_BONES049 = ('Base', 'Bend', 'Tip')


def _rig_bones049(arm):
    prev = None
    for i, name in enumerate(_RIG_BONES049):
        bone = arm.edit_bones.new(name)
        bone.head = (0.0, 0.0, -2.25 + i * 1.5)
        bone.tail = (0.0, 0.0, -0.75 + i * 1.5)
        bone.roll = 0.0
        bone.use_deform = True
        if prev:
            bone.parent = prev
            bone.use_connect = True
        prev = bone


def _rig_pose049(rig):
    from math import radians
    for name, angle, limit in zip(_RIG_BONES049, (-23, 66, -59), (45, 78, 72)):
        pb = rig.pose.bones[name]
        pb.rotation_mode = 'XYZ'
        pb.rotation_euler.z = radians(angle)
        ctrl = pb.constraints.new('LIMIT_ROTATION')
        ctrl.name = "关节角度"
        ctrl.owner_space = 'LOCAL'
        ctrl.use_transform_limit = True
        ctrl.use_limit_x = ctrl.use_limit_y = ctrl.use_limit_z = True
        ctrl.min_x, ctrl.max_x = radians(-40), radians(40)
        ctrl.min_y, ctrl.max_y = radians(-30), radians(30)
        ctrl.min_z, ctrl.max_z = radians(-limit), radians(limit)
    rig.data.bones.active = rig.data.bones['Bend']
    # Selection belongs to the pose channel on newer hosts.
    for name in _RIG_BONES049:
        pb = rig.pose.bones[name]
        (pb if hasattr(pb, 'select') else pb.bone).select = name == 'Bend'


def _rig_skin049(rig, fresh, link):
    import math

    def paint(name, rgb, metal, rough):
        mat = fresh(bpy.data.materials, name)
        mat.diffuse_color = (*rgb, 1.0)
        mat.metallic = metal
        mat.roughness = rough
        if mat.node_tree is None:
            mat.use_nodes = True
        shader = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        shader.inputs["Base Color"].default_value = mat.diffuse_color
        shader.inputs["Metallic"].default_value = metal
        shader.inputs["Roughness"].default_value = rough
        return mat

    palette = [paint("软管 · 孔雀蓝", (0.025, 0.36, 0.38), 0.21, 0.28),
               paint("软管 · 黄铜", (0.91, 0.40, 0.07), 0.72, 0.23),
               paint("软管 · 石墨", (0.024, 0.039, 0.062), 0.35, 0.34)]
    # Each profile point gives height, radius and the incoming band's material.
    profile = [(0.0, .32, 2), (.025, .35, 1), (.08, .35, 1), (.10, .33, 1),
               (.12, .29, 2), (.24, .29, 2), (.25, .33, 1), (.32, .33, 1),
               (.35, .30, 1), (.39, .25, 2)]
    for i in range(18):
        z = .40 + i * .20
        material = 1 if i in (0, 8, 9, 17) else 0
        profile.extend([(z, .242, 2), (z + .020, .249, 0), (z + .045, .277, material),
                        (z + .068, .282, material), (z + .122, .282, material),
                        (z + .145, .277, material), (z + .170, .249, material),
                        (z + .190, .242, 0)])
    profile.extend([(4.01, .25, 2), (4.035, .31, 1), (4.12, .31, 1),
                    (4.15, .28, 1), (4.26, .28, 2), (4.30, .26, 2),
                    (4.39, .18, 1), (4.46, .18, 1), (4.50, .15, 1)])
    sides = 28
    unit = [(math.cos(math.tau * i / sides), math.sin(math.tau * i / sides)) for i in range(sides)]
    points = [(x * r, y * r, z - 2.25) for z, r, _ in profile for x, y in unit]
    faces = [tuple(reversed(range(sides)))]
    indices = [2]
    for j, (_, _, mat) in enumerate(profile[1:]):
        for i in range(sides):
            a, b = j * sides + i, j * sides + (i + 1) % sides
            faces.append((a, b, b + sides, a + sides))
            indices.append(mat)
    faces.append(tuple(range(len(points) - sides, len(points))))
    indices.append(2)
    mesh = fresh(bpy.data.meshes, "波纹软管")
    mesh.from_pydata(points, [], faces)
    for mat in palette:
        mesh.materials.append(mat)
    mesh.polygons.foreach_set('material_index', indices)
    mesh.polygons.foreach_set('use_smooth', [False] + [True] * (len(faces) - 2) + [False])
    mesh.update()
    hose = link("波纹软管", mesh)
    hose.parent = rig
    groups = [hose.vertex_groups.new(name=k) for k in _RIG_BONES049]
    for j, (z, _, _) in enumerate(profile):
        # One smoothstep across each joint. Blend at most two neighbouring bones.
        i = 0 if z <= 2.25 else 1
        t = min(1.0, max(0.0, (z - (i + 1) * 1.5 + .52) / 1.04))
        t = t * t * (3 - 2 * t)
        ring = list(range(j * sides, (j + 1) * sides))
        if t < 1:
            groups[i].add(ring, 1.0 - t, 'REPLACE')
        if t > 0:
            groups[i + 1].add(ring, t, 'REPLACE')
    hose.vertex_groups.active_index = 1
    mod = hose.modifiers.new("骨骼 · 保持体积", 'ARMATURE')
    mod.object = rig
    mod.use_vertex_groups = True
    mod.use_bone_envelopes = False
    mod.use_deform_preserve_volume = True
    return hose


def _rig_build049(context, demo, owned):
    from mathutils import Vector

    def fresh(pool, *args):
        item = pool.new(*args)
        owned.append((pool, item))
        return item

    def link(name, data):
        obj = fresh(bpy.data.objects, name, data)
        demo.collection.objects.link(obj)
        return obj

    def aim(obj, xyz):
        obj.location = xyz
        obj.rotation_euler = (Vector((0, 0, -.28)) - obj.location).to_track_quat('-Z', 'Y').to_euler()
        obj.hide_viewport = True
        return obj

    if context.window.scene != demo or context.scene != demo or context.view_layer != demo.view_layers[0]:
        raise RuntimeError("骨骼场景未激活")
    layer = demo.view_layers[0]
    fmt = demo.render.image_settings
    fmt.color_management = 'OVERRIDE'
    fmt.color_management = 'FOLLOW_SCENE'
    if not fmt.linear_colorspace_settings.name:
        raise RuntimeError("骨骼示例输出色彩空间未就绪")
    demo.render.resolution_x, demo.render.resolution_y = 960, 960
    demo.render.resolution_percentage = 100
    demo.render.filepath = ""
    arm = fresh(bpy.data.armatures, "软管骨架")
    arm.display_type = 'OCTAHEDRAL'
    arm.show_names = True
    rig = link("软管骨架", arm)
    rig.show_in_front = True
    layer.update()
    layer.objects.active = rig
    rig.select_set(True, view_layer=layer)
    mode = bpy.ops.object.mode_set
    if context.active_object != rig or context.object != rig or not mode.poll():
        raise RuntimeError("无法激活骨架")
    try:
        if mode('EXEC_DEFAULT', False, mode='EDIT') != {'FINISHED'} or context.edit_object != rig:
            raise RuntimeError("无法编辑骨架")
        _rig_bones049(arm)
    finally:
        if rig.mode == 'EDIT' and mode('EXEC_DEFAULT', False, mode='OBJECT') != {'FINISHED'}:
            raise RuntimeError("无法退出骨架编辑")
    if rig.mode != 'OBJECT' or len(arm.bones) != 3:
        raise RuntimeError("骨架未能完整创建")
    _rig_pose049(rig)
    hose = _rig_skin049(rig, fresh, link)
    demo.world = fresh(bpy.data.worlds, "骨骼 · 夜蓝")
    demo.world.color = (.027, .045, .082)
    cam = aim(link("骨骼 · 相机", fresh(bpy.data.cameras, "骨骼 · 相机")), (2, -10, 1.5))
    cam.data.type = 'ORTHO'
    cam.data.ortho_scale = 5.45
    demo.camera = cam
    for name, xyz, power, rgb in (("主光", (-3, -4, 4), 790, (1.0, .87, .73)),
                                   ("轮廓灯", (3, 2, 2), 940, (.58, .82, 1.0)),
                                   ("补光", (2, -4, -2), 350, (.72, .87, 1.0))):
        light = fresh(bpy.data.lights, "骨骼 · " + name, 'AREA')
        light.energy, light.size, light.color = power, 4.0, rgb
        aim(link(light.name, light), xyz)
    layer.update()
    if (context.active_object != rig or not rig.visible_get(view_layer=layer)
            or not hose.visible_get(view_layer=layer) or not rig.select_get(view_layer=layer)
            or len(hose.vertex_groups) != 3 or hose.modifiers[0].object != rig):
        raise RuntimeError("请检查当前视图的骨架与网格显示设置")


class SCENE_OT_jinzhao_rig049(bpy.types.Operator):
    bl_idname = "scene.jinzhao_rig049"
    bl_label = "骨骼与权重示例"
    bl_description = "在独立场景创建三节软管，含可编辑骨骼、关节角度限制和渐变权重。不自动保存"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return _rigid_ready048(context) and "_jinzhao_demo048" not in context.scene

    def execute(self, context):
        if not self.poll(context):
            return {'CANCELLED'}
        win = context.window
        original, previous = win.scene, win.view_layer
        demo, owned = None, []
        try:
            demo = bpy.data.scenes.new("骨骼与权重示例")
            demo["_jinzhao_demo048"] = "rig"
            demo["_jinzhao_scene048"] = original
            demo["_jinzhao_layer048"] = previous.name
            _rigid_switch048(win, demo, demo.view_layers[0])
            _rig_build049(context, demo, owned)
        except Exception as exc:
            errors = []
            try:
                if demo and win.scene == demo and context.mode != 'OBJECT':
                    if not context.active_object or not any(context.active_object == item for _, item in owned):
                        raise RuntimeError("示例编辑模式仍在使用")
                    if bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode='OBJECT') != {'FINISHED'}:
                        raise RuntimeError("无法退出示例编辑")
                _rigid_switch048(win, original, previous)
                if demo:
                    bpy.data.scenes.remove(demo)
            except Exception as error:
                errors.append(str(error))
            if not errors:
                for pool, item in reversed(owned):
                    try:
                        if item.users:
                            errors.append(item.name)
                        else:
                            pool.remove(item, do_unlink=False)
                    except Exception as error:
                        errors.append(str(error))
            if errors:
                self.report({'ERROR'}, "骨骼示例清理不完整，请撤销：" + " / ".join(errors))
                return {'FINISHED'}
            self.report({'WARNING'}, "未创建骨骼示例：" + str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "已创建骨架。进入姿态模式旋转 Bend，或选软管编辑权重。物体模式可返回原场景")
        return {'FINISHED'}


class SCENE_OT_jinzhao_restore_rig049(bpy.types.Operator):
    bl_idname = "scene.jinzhao_restore_rig049"
    bl_label = "返回原场景"
    bl_description = "切回原场景及其视图层，保留骨骼示例和本次编辑"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return _rigid_ready048(context) and context.scene.get("_jinzhao_demo048") == "rig"

    def execute(self, context):
        win = context.window
        demo, layer = win.scene, win.view_layer
        original, key = demo.get("_jinzhao_scene048"), demo.get("_jinzhao_layer048")
        if (not isinstance(original, bpy.types.Scene) or original == demo or original.is_missing
                or not isinstance(key, str) or not original.view_layers.get(key)):
            self.report({'WARNING'}, "原场景或视图层已变化，请从场景列表手动切换")
            return {'CANCELLED'}
        try:
            _rigid_switch048(win, original, original.view_layers[key])
        except Exception:
            _rigid_switch048(win, demo, layer)
            self.report({'WARNING'}, "无法返回原场景，请从场景列表手动切换")
            return {'CANCELLED'}
        return {'FINISHED'}


def _rig_menu049(layout, context):
    if context.mode == 'OBJECT':
        if "_jinzhao_demo048" not in context.scene:
            layout.operator("scene.jinzhao_rig049", icon='ARMATURE_DATA')
        elif context.scene.get("_jinzhao_demo048") == "rig":
            layout.operator("scene.jinzhao_restore_rig049", icon='SCENE_DATA')


# SPDX-License-Identifier: GPL-3.0-or-later
# Edit only deform groups of a single armature, preserving the BMesh selection.
def _weights_plan049(weights, deform, fixed, target, amount):
    import math
    groups = {key: value for key, value in weights.items() if key in deform}
    if any(not 0.0 <= x <= 1.0 for x in groups.values()):
        raise ValueError("选区含无效骨骼权重，请先检查网格")
    remaining = 1.0 - math.fsum(x for k, x in groups.items() if k in fixed)
    others = {k: x for k, x in groups.items() if k not in fixed and k != target and x > 0.0}
    total = math.fsum(others.values())
    if remaining < -1.0e-7:
        raise ValueError("部分顶点的锁定权重之和已超过 1")
    if target is not None:
        if target not in deform or target in fixed or not 0.0 <= amount <= 1.0:
            raise ValueError("请选择可编辑的变形骨骼组并检查权重")
        remaining -= amount
        if remaining < -1.0e-7:
            raise ValueError("设置值与锁定权重之和超过 1")
    if remaining > 1.0e-7 and total == 0.0:
        raise ValueError("部分顶点没有能分配剩余权重的组，请调整选区、权重或组锁")
    updates = {k: (x / total) * max(0.0, remaining) for k, x in others.items()}
    if target is not None and (amount or target in groups):
        updates[target] = amount
    return {k: (groups.get(k), x) for k, x in updates.items()
            if k not in groups or abs(x - groups[k]) > 1.0e-8}


def _weights_write049(group, index, value):
    group[index] = value


class _WeightsRestoreError049(Exception):
    pass


def _weights_apply049(context, action, amount):
    import bmesh
    import math
    obj = context.edit_object
    if (context.mode != 'EDIT_MESH' or len(context.objects_in_mode) != 1 or not obj
            or obj.type != 'MESH' or obj != context.active_object
            or not obj.is_editable or obj.library or obj.override_library
            or obj.data.users != 1 or not obj.data.is_editable or obj.data.library or obj.data.override_library):
        raise ValueError("请仅编辑一个本地单用户网格")
    mods = [m for m in obj.modifiers if m.type == 'ARMATURE']
    if len(mods) != 1 or not mods[0].object or not mods[0].use_vertex_groups:
        raise ValueError("需要一个已指定骨架且启用顶点组的骨架修改器")
    if action not in {'NORMALIZE', 'ASSIGN'}:
        raise ValueError("不支持此权重操作")
    bones = mods[0].object.data.bones
    groups = obj.vertex_groups
    deform = {g.index for g in groups if g.name in bones and bones[g.name].use_deform}
    fixed = {g.index for g in groups if g.index in deform and g.lock_weight}
    if not deform:
        raise ValueError("网格没有与变形骨骼同名的顶点组")
    if mods[0].vertex_group and groups.get(mods[0].vertex_group) and groups[mods[0].vertex_group].index in deform:
        raise ValueError("骨架修改器的遮罩与变形组同名，请先拆分")
    target = None
    if action == 'ASSIGN':
        if not groups.active or groups.active.index not in deform or groups.active.lock_weight:
            raise ValueError("请在顶点组中选中一个未锁定的变形骨骼组")
        target = groups.active.index
    mesh = obj.data
    bm = bmesh.from_edit_mesh(mesh)
    layer = bm.verts.layers.deform.active
    if layer is None:
        raise ValueError("网格还没有权重数据，请先绑定骨骼")
    planned = []
    count = 0
    for v in bm.verts:
        if v.hide or not v.select:
            continue
        count += 1
        updates = _weights_plan049(dict(v[layer].items()), deform, fixed, target, amount)
        if updates:
            planned.append((v, updates))
    if not count:
        raise ValueError("请先选中可见顶点")
    if not planned:
        return 0, count
    attempted = 0
    try:
        for v, updates in planned:
            attempted += 1
            group = v[layer]
            for index, (old, value) in updates.items():
                _weights_write049(group, index, value)
                if abs(group[index] - value) > 1.0e-7:
                    raise ValueError("写入后权重不符")
            if abs(math.fsum(x for k, x in group.items() if k in deform) - 1.0) > 1.0e-6:
                raise ValueError("写入后骨骼权重之和不为 1")
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    except Exception as exc:
        try:
            for pos in range(attempted - 1, -1, -1):
                v, updates = planned[pos]
                group = v[layer]
                for index, (old, value) in updates.items():
                    if old is None:
                        if index in group:
                            del group[index]
                    else:
                        group[index] = old
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        except Exception as restore:
            raise _WeightsRestoreError049("权重恢复不完整，请立即撤销") from restore
        raise ValueError("写入失败，已恢复选区权重") from exc
    return len(planned), count


class MESH_OT_jinzhao_weights049(bpy.types.Operator):
    bl_idname = "mesh.jinzhao_weights049"
    bl_label = "选区骨骼权重"
    bl_description = "仅修改可见选点的变形骨骼组。保留锁定组和非变形组，按原比例分配剩余权重"
    bl_options = {'REGISTER', 'UNDO'}

    action: bpy.props.EnumProperty(name="操作", items=(
        ('NORMALIZE', "归一化", "按比例调整未锁定的变形权重，使总和为 1"),
        ('ASSIGN', "设置活动组", "固定活动顶点组的权重，并按比例分配给其他未锁定的变形组")),
        default='NORMALIZE', options={'SKIP_SAVE'})
    amount: bpy.props.FloatProperty(name="活动组权重", min=0.0, max=1.0, default=0.5,
                                    subtype='FACTOR', options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH' and context.edit_object is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=340)

    def draw(self, context):
        self.layout.prop(self, 'action')
        if self.action == 'ASSIGN':
            group = context.edit_object.vertex_groups.active
            self.layout.label(text="当前组 · " + (group.name if group else "未选择"))
            self.layout.prop(self, 'amount')
        self.layout.label(text="保留锁定组、非变形组和隐藏顶点")

    def execute(self, context):
        try:
            changed, count = _weights_apply049(context, self.action, self.amount)
        except _WeightsRestoreError049 as exc:
            self.report({'ERROR'}, str(exc))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"已检查 {count} 个可见选点，更新 {changed} 个")
        return {'FINISHED'} if changed else {'CANCELLED'}


# SPDX-License-Identifier: GPL-2.0-or-later
# The original 049 operator still creates a static pose. Only this scene gets an Action.
def _motion_curve0410(bag, bone, angles):
    from math import radians
    path = bone.path_from_id('rotation_euler')
    curve = bag.fcurves.new(data_path=path, index=2)
    curve.group = bag.groups.new(name=bone.name)
    curve.select = True
    repeat = curve.modifiers.new(type='CYCLES')
    repeat.mode_before = repeat.mode_after = 'REPEAT'
    # A 48-frame period. The shared endpoint and cyclic handles keep the join smooth.
    curve.keyframe_points.add(count=len(angles) + 1)
    for i, point in enumerate(curve.keyframe_points):
        point.co = (1 + i * 6, radians(angles[i % len(angles)]))
        point.interpolation = 'BEZIER'
        point.handle_left_type = point.handle_right_type = 'AUTO_CLAMPED'
        point.select_control_point = point.select_left_handle = point.select_right_handle = True
    curve.update()
    if len(curve.keyframe_points) != 9 or abs(curve.evaluate(4) - curve.evaluate(52)) > 1.0e-5:
        raise RuntimeError("无法建立循环曲线")


def _motion_build0410(context, demo, owned):
    _rig_build049(context, demo, owned)
    rig = context.active_object
    if (not rig or rig.type != 'ARMATURE' or rig.animation_data or
            not any(item == rig for _, item in owned)):
        raise RuntimeError("无法确认新建骨架")
    demo.frame_start, demo.frame_end = 1, 49
    demo.render.fps, demo.render.fps_base = 24, 1.0
    action = bpy.data.actions.new("软管 · 循环摆动")
    # Rollback unlinks the rig before removing its Action.
    owned.insert(0, (bpy.data.actions, action))
    slot = action.slots.new(id_type='OBJECT', name=rig.name)
    layer = action.layers.new(name="摆动")
    strip = layer.strips.new(type='KEYFRAME')
    bag = strip.channelbags.new(slot=slot)
    # Offset the three turns so the movement travels along the hose.
    poses = ((-16, -8, 8, 18, 16, 8, -8, -18),
             (48, 41, 7, -28, -48, -41, -7, 28),
             (-29, -53, -41, -9, 29, 53, 41, 9))
    for name, angles in zip(_RIG_BONES049, poses):
        _motion_curve0410(bag, rig.pose.bones[name], angles)
    action.use_frame_range = True
    action.frame_start, action.frame_end = 1.0, 49.0
    action.use_cyclic = True
    adt = rig.animation_data_create()
    adt.action = action
    adt.action_slot = slot
    if adt.action != action or adt.action_slot != slot or len(bag.fcurves) != 3:
        raise RuntimeError("无法绑定软管动画")
    for frame, title in ((1, "起势"), (13, "摆出"), (25, "反向"), (37, "回摆"), (49, "循环接点")):
        demo.timeline_markers.new(title, frame=frame)
    action.update_tag()
    demo.frame_set(1)


class SCENE_OT_jinzhao_motion0410(bpy.types.Operator):
    bl_idname = "scene.jinzhao_motion0410"
    bl_label = "骨骼动画示例"
    bl_description = "在独立场景创建三节软管动画，播放第 1 至 49 帧查看循环摆动"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return _rigid_ready048(context) and "_jinzhao_demo048" not in context.scene

    def execute(self, context):
        if not self.poll(context):
            return {'CANCELLED'}
        win = context.window
        original, previous = win.scene, win.view_layer
        demo, owned = None, []
        try:
            demo = bpy.data.scenes.new("骨骼动画示例")
            demo["_jinzhao_demo048"] = "motion"
            demo["_jinzhao_scene048"] = original
            demo["_jinzhao_layer048"] = previous.name
            _rigid_switch048(win, demo, demo.view_layers[0])
            _motion_build0410(context, demo, owned)
        except Exception as exc:
            errors = []
            try:
                if demo and win.scene == demo and context.mode != 'OBJECT':
                    if not context.active_object or not any(context.active_object == item for _, item in owned):
                        raise RuntimeError("示例编辑模式仍在使用")
                    if bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode='OBJECT') != {'FINISHED'}:
                        raise RuntimeError("无法退出示例编辑")
                _rigid_switch048(win, original, previous)
                if demo:
                    bpy.data.scenes.remove(demo)
            except Exception as error:
                errors.append(str(error))
            if not errors:
                for pool, item in reversed(owned):
                    try:
                        if item.users:
                            errors.append(item.name)
                        else:
                            pool.remove(item, do_unlink=False)
                    except Exception as error:
                        errors.append(str(error))
            if errors:
                self.report({'ERROR'}, "动画示例清理不完整，请撤销：" + " / ".join(errors))
                return {'FINISHED'}
            self.report({'WARNING'}, "未创建骨骼动画示例：" + str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "播放第 1 至 49 帧查看循环摆动。暂停后可在物体模式返回原场景")
        return {'FINISHED'}


class SCENE_OT_jinzhao_restore_motion0410(bpy.types.Operator):
    bl_idname = "scene.jinzhao_restore_motion0410"
    bl_label = "返回原场景"
    bl_description = "切回原场景及视图层，保留动画示例和本次编辑"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return _rigid_ready048(context) and context.scene.get("_jinzhao_demo048") == "motion"

    def execute(self, context):
        return SCENE_OT_jinzhao_restore_rig049.execute(self, context)


def _motion_menu0410(layout, context):
    if context.mode == 'OBJECT':
        if "_jinzhao_demo048" not in context.scene:
            layout.operator("scene.jinzhao_motion0410", icon='ACTION')
        elif context.scene.get("_jinzhao_demo048") == "motion":
            layout.operator("scene.jinzhao_restore_motion0410", icon='SCENE_DATA')


# The active object's slot, the editor filter and point selection are separate.
# Never walk Action.fcurves (the legacy accessor sees only the first slot).
def _timing_filter0410(context, action, slot):
    def editor(area):
        if not area:
            return ''
        if area.type == 'GRAPH_EDITOR':
            return 'GRAPH' if area.spaces.active.mode == 'FCURVES' else ''
        if area.type == 'DOPESHEET_EDITOR':
            mode = area.spaces.active.mode
            return mode if mode in {'DOPESHEET', 'ACTION', 'TIMELINE'} else ''
        return ''

    area = context.area
    if not area or area.type == 'VIEW_3D':
        areas = [a for a in context.screen.areas if editor(a)]
        explicit = [a for a in areas if editor(a) != 'TIMELINE']
        choices = explicit or areas
        if len(choices) != 1:
            raise ValueError("请在目标摄影表或曲线编辑器的关键帧菜单中操作")
        area = choices[0]
    mode = editor(area)
    if not mode:
        raise ValueError("请切换到摄影表、动作或曲线编辑器")
    space = area.spaces.active
    if mode == 'ACTION':
        if getattr(space, 'action', action) != action or getattr(space, 'action_slot', slot) != slot:
            raise ValueError("动作编辑器与当前对象的动作槽不一致")
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    if region is None:
        raise ValueError("无法读取动画编辑区域")
    with context.temp_override(area=area, region=region):
        visible = {f.as_pointer() for f in context.visible_fcurves or ()}
        editable = {f.as_pointer() for f in context.editable_fcurves or ()}
    return visible, editable


def _timing_plan0410(context, interpolation):
    from math import isfinite
    if interpolation is not None and interpolation not in {'CONSTANT', 'LINEAR', 'BEZIER'}:
        raise ValueError("未知插值方式")
    if context.mode not in {'OBJECT', 'POSE'} or not context.screen or context.screen.is_animation_playing:
        raise ValueError("请停止播放并进入物体或姿态模式")
    obj = context.active_object
    viewport = context.space_data if context.area and context.area.type == 'VIEW_3D' else None
    if (not obj or obj != context.view_layer.objects.active or not obj.select_get() or
            not obj.visible_get(view_layer=context.view_layer, viewport=viewport) or
            obj.hide_select or not obj.is_editable or obj.library or obj.override_library):
        raise ValueError("请激活可见、可编辑的本地对象")
    adt = obj.animation_data
    action = adt.action if adt else None
    if not action or not action.is_editable or action.library or action.override_library:
        raise ValueError("当前对象需要可编辑的本地动作")
    if adt.use_tweak_mode or adt.action_tweak_storage or context.scene.is_nla_tweakmode:
        raise ValueError("请先退出非线性动画的调整模式")
    if action.users != 1 + int(action.use_fake_user):
        raise ValueError("动作有多个引用，请先为当前对象创建独立副本")
    slot = adt.action_slot
    if (not slot or slot.id_data != action or slot.handle != adt.action_slot_handle or
            slot.target_id_type != 'OBJECT' or list(slot.users()) != [obj]):
        raise ValueError("无法确认当前对象独占的动作槽")
    if (not action.is_action_layered or len(action.layers) != 1 or
            len(action.layers[0].strips) != 1 or action.layers[0].strips[0].type != 'KEYFRAME'):
        raise ValueError("需要单层、单片段的关键帧动作")
    strip = action.layers[0].strips[0]
    bags = [b for b in strip.channelbags if b.slot_handle == slot.handle]
    if len(bags) != 1 or bags[0].slot != slot:
        raise ValueError("当前动作槽没有唯一的曲线集合")
    visible, editable = _timing_filter0410(context, action, slot)
    posing = context.mode == 'POSE'
    bones = set()
    if obj.type == 'ARMATURE':
        selected = (context.selected_pose_bones or ()) if posing else obj.pose.bones
        for pb in selected:
            if pb.id_data != obj or pb.bone.hide or pb.bone.hide_select:
                continue
            collections = pb.bone.collections
            if not collections or any(c.is_visible_effectively for c in collections):
                bones.add(pb.path_from_id())
    changes = []
    found = 0
    channels = set()
    for fc in bags[0].fcurves:
        if fc.hide or fc.as_pointer() not in visible:
            continue
        path = fc.data_path
        if path.startswith('pose.bones['):
            match = re.match(r'pose\.bones\["(?:[^"\\]|\\.)*"\]', path)
            if not match or match.group() not in bones:
                continue
        elif posing:
            continue
        keys = [p for p in fc.keyframe_points if p.select_control_point]
        if not keys:
            continue
        group = fc.group
        if (fc.as_pointer() not in editable or fc.lock or fc.mute or not fc.is_valid or
                (group and (group.mute or group.lock))):
            raise ValueError("所选曲线或通道组已锁定、禁用或不可编辑")
        channel = (path, fc.array_index)
        if channel in channels or fc.sampled_points:
            raise ValueError("无法编辑重复或采样的曲线")
        channels.add(channel)
        try:
            value = obj.path_resolve(path)
            if not isinstance(value, float) and fc.array_index >= 0:
                value = value[fc.array_index]
            elif fc.array_index != 0:
                raise ValueError()
            if not isinstance(value, float):
                raise ValueError()
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            raise ValueError("请只选择可连续插值的数值曲线") from None
        previous = None
        for p in fc.keyframe_points:
            frame, value = p.co
            if not isfinite(frame) or not isfinite(value) or (previous is not None and frame <= previous):
                raise ValueError("曲线存在无效或重叠关键帧")
            previous = frame
        for p in keys:
            if p.is_property_readonly("interpolation"):
                raise ValueError("所选关键帧只读")
            found += 1
            if interpolation is None or p.interpolation != interpolation:
                changes.append((p, p.interpolation))
    if not found:
        raise ValueError("请选择当前对象可见曲线的关键帧中心，姿态模式还需选中对应骨骼")
    return action, changes


class _TimingRestoreError0410(Exception):
    pass


def _timing_set0410(point, value):
    point.interpolation = value


def _timing_apply0410(context, interpolation):
    action, changes = _timing_plan0410(context, interpolation)
    if not changes:
        return 0
    touched = []
    try:
        for point, old in changes:
            touched.append((point, old))
            _timing_set0410(point, interpolation)
        if any(point.interpolation != interpolation for point, _ in changes):
            raise ValueError("关键帧未接受所选插值")
        # RNA notifies animation changes. FCurve.update() also recomputes
        # neighbouring handles, which must stay untouched for this command.
        action.update_tag()
    except Exception as exc:
        failed = False
        for point, old in reversed(touched):
            try:
                if point.interpolation != old:
                    point.interpolation = old
                if point.interpolation != old:
                    failed = True
            except Exception:
                failed = True
        if failed:
            raise _TimingRestoreError0410("插值恢复不完整，请立即撤销") from exc
        raise ValueError("插值修改失败，已恢复原值") from exc
    return len(changes)


class ANIM_OT_jinzhao_timing0410(bpy.types.Operator):
    bl_idname = "anim.jinzhao_timing0410"
    bl_label = "所选关键帧插值"
    bl_description = "修改当前对象或所选姿态骨骼的可见关键帧至下一关键帧的插值，保留时间和手柄"
    bl_options = {'REGISTER', 'UNDO'}

    interpolation: bpy.props.EnumProperty(name="插值", items=(
        ('LINEAR', "线性", "匀速过渡到下一关键帧"),
        ('CONSTANT', "常值", "保持当前值直至下一关键帧"),
        ('BEZIER', "贝塞尔", "沿现有手柄平滑过渡")), default='LINEAR')

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return bool(context.mode in {'OBJECT', 'POSE'} and obj and
                    obj.animation_data and obj.animation_data.action)

    def execute(self, context):
        try:
            changed = _timing_apply0410(context, self.interpolation)
        except _TimingRestoreError0410 as exc:
            self.report({'ERROR'}, str(exc))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if not changed:
            self.report({'INFO'}, "所选关键帧已使用该插值")
            return {'CANCELLED'}
        self.report({'INFO'}, f"已更新 {changed} 个关键帧的插值")
        return {'FINISHED'}


class OHOS_MT_timing0410(bpy.types.Menu):
    bl_idname = "OHOS_MT_timing0410"
    bl_label = "所选关键帧插值"

    def draw(self, context):
        self.layout.label(text="所选姿态骨骼" if context.mode == 'POSE' else "当前对象")
        for value, label in (('LINEAR', "线性"), ('CONSTANT', "常值"), ('BEZIER', "贝塞尔")):
            self.layout.operator("anim.jinzhao_timing0410", text=label).interpolation = value


def _timing_menu0410(layout, context):
    if context.mode in {'OBJECT', 'POSE'}:
        layout.menu("OHOS_MT_timing0410", text="所选关键帧插值")
        layout.menu("OHOS_MT_preview0410", text="时间轴预览")


def _timing_draw0410(self, context):
    space = context.space_data
    if getattr(space, 'mode', '') in {'FCURVES', 'DOPESHEET', 'ACTION'}:
        _timing_menu0410(self.layout, context)


_timing_hooks0410 = []


def _timing_register0410():
    for name in ('DOPESHEET_MT_key', 'GRAPH_MT_key'):
        menu = getattr(bpy.types, name, None)
        if menu and menu not in _timing_hooks0410:
            menu.append(_timing_draw0410)
            _timing_hooks0410.append(menu)


def _timing_unregister0410():
    while _timing_hooks0410:
        _timing_hooks0410.pop().remove(_timing_draw0410)


# SPDX-License-Identifier: GPL-3.0-or-later
def _preview_state0410(scene):
    return scene.use_preview_range, scene.frame_preview_start, scene.frame_preview_end


def _preview_write0410(scene, state):
    active, start, end = state
    if (scene.frame_preview_start, scene.frame_preview_end) != (start, end):
        # In 4.5.9 the RNA setter resets the opposite bound while the flag is off.
        scene.use_preview_range = True
        scene.frame_preview_start = start
        scene.frame_preview_end = end
    scene.use_preview_range = active
    if _preview_state0410(scene) != state:
        raise ValueError("未能设置完整的预览范围")


def _preview_bounds0410(context, mode):
    import math
    scene = context.scene
    if (not scene or scene.library or scene.override_library or not scene.is_editable or
            not context.screen or context.screen.is_animation_playing or
            any(scene.is_property_readonly(k) for k in (
                "frame_preview_start", "frame_preview_end", "use_preview_range"))):
        raise ValueError("请暂停播放并使用可编辑的本地场景")
    if mode == 'CLEAR':
        return False, scene.frame_preview_start, scene.frame_preview_end
    if mode not in {'KEYS', 'CYCLE'}:
        raise ValueError("未知预览模式")
    action, points = _timing_plan0410(context, None)
    frames = {float(p.co.x) for p, _ in points}
    if len(frames) < 2:
        raise ValueError("请至少选择两个不同时间的关键帧")
    low, high = min(frames), max(frames)
    start, end = math.floor(low), math.ceil(high)
    if mode == 'CYCLE':
        if not (action.use_frame_range and action.use_cyclic and
                start == low == action.frame_start and end == high == action.frame_end and
                end - start > 1):
            raise ValueError("请选中循环动作的完整整数帧起点与接点")
        end -= 1
    return True, start, end


class ANIM_OT_jinzhao_preview0410(bpy.types.Operator):
    bl_idname = "anim.jinzhao_preview0410"
    bl_label = "关键帧预览范围"
    bl_description = "按可见选点设置时间轴预览范围，保留渲染起止帧、当前帧和曲线"
    bl_options = {'UNDO'}

    mode: bpy.props.EnumProperty(name="预览范围", items=(
        ('KEYS', "所选关键帧", "包含所选起止点，子帧向外取整"),
        ('CYCLE', "循环动作去尾帧", "预览整个循环动作并略过重复的末帧"),
        ('CLEAR', "关闭预览范围", "使用场景原始帧范围，保留预览起止值")),
        default='KEYS', options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.screen and not context.screen.is_animation_playing)

    def execute(self, context):
        scene = context.scene
        old = _preview_state0410(scene)
        try:
            goal = _preview_bounds0410(context, self.mode)
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if old == goal:
            self.report({'INFO'}, "已使用该预览范围")
            return {'CANCELLED'}
        try:
            _preview_write0410(scene, goal)
        except Exception:
            try:
                _preview_write0410(scene, old)
            except Exception:
                self.report({'ERROR'}, "预览范围恢复不完整，请立即撤销")
                return {'FINISHED'}
            self.report({'WARNING'}, "无法应用预览范围，已恢复原值")
            return {'CANCELLED'}
        self.report({'INFO'}, f"预览第 {goal[1]} 至 {goal[2]} 帧" if goal[0] else "已关闭预览范围")
        return {'FINISHED'}


class OHOS_MT_preview0410(bpy.types.Menu):
    bl_idname = "OHOS_MT_preview0410"
    bl_label = "时间轴预览"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        playing = context.screen.is_animation_playing
        if not bpy.app.background:
            layout.operator("screen.animation_play", text="停止播放" if playing else "播放",
                            icon='PAUSE' if playing else 'PLAY')
        if scene.use_preview_range:
            layout.label(text=f"预览 {scene.frame_preview_start} – {scene.frame_preview_end}")
            layout.operator("anim.jinzhao_preview0410", text="关闭预览范围").mode = 'CLEAR'
        if not playing:
            layout.operator("anim.jinzhao_preview0410", text="预览所选关键帧").mode = 'KEYS'
            layout.operator("anim.jinzhao_preview0410", text="循环动作去尾帧").mode = 'CYCLE'


def _ops(layout, context, compact):
    if context.mode in {'EDIT_MESH', 'OBJECT'}:
        editing = context.mode == 'EDIT_MESH'
        layout.label(text="Edit Mode" if editing else "Object Mode")
        layout.operator("ohos.mesh_mode", text="Exit Edit Mode" if editing else "Enter Edit Mode")
    else:
        layout.label(text=context.mode.replace("_", " ").title())
    layout.operator("ohos.snapshot", text="Save New Copy")
    layout.menu("OHOS_MT_projects", text="Open Copy")
    if context.mode == "OBJECT":
        layout.menu("OHOS_MT_assets043", text="资产库")
        layout.operator('scene.jinzhao_three_point045', text='三点布光', icon='LIGHT_AREA')
        layout.operator('scene.jinzhao_camera046', text='自动取景', icon='CAMERA_DATA')
    elif context.mode in {'SCULPT', 'PAINT_TEXTURE'} and context.active_object and context.active_object.type == 'MESH':
        layout.menu("OHOS_MT_brush044", text="常用笔刷")
    if context.mode in {'OBJECT', 'EDIT_MESH'}:
        layout.menu("OHOS_MT_pencil047", text="蜡笔线稿")
    _rigid_menu048(layout, context)
    _cloth_menu048(layout, context)
    _rig_menu049(layout, context)
    _motion_menu0410(layout, context)
    _timing_menu0410(layout, context)
    if context.mode == 'EDIT_MESH' and context.edit_object and any(
            m.type == 'ARMATURE' for m in context.edit_object.modifiers):
        layout.operator('mesh.jinzhao_weights049', text="选区骨骼权重", icon='GROUP_VERTEX')
    if hasattr(bpy.types, 'TOPBAR_MT_editor_menus'):
        layout.menu("TOPBAR_MT_editor_menus", text="今朝3D 菜单")
    if compact and context.window and not context.screen.show_fullscreen:
        layout.template_ID(context.window, "workspace")
    layout.separator()
    if context.mode == 'EDIT_MESH':
        layout.menu("OHOS_MT_sculpt_mask044", text="雕刻遮罩")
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
        layout.operator("object.jinzhao_retopo044", text="重拓扑贴合")
        if context.active_object and context.active_object.type == 'MESH':
            layout.separator()
            for key, name in [('MIRROR', 'Mirror'), ('SUBSURF', 'Subdivision Surface'),
                              ('SOLIDIFY', 'Solidify'), ('BEVEL', 'Bevel')]:
                layout.operator("object.modifier_add", text=name).type = key
            layout.separator()
            layout.operator("object.jinzhao_linear_array", text="线性阵列")
            layout.operator("object.jinzhao_radial_array", text="环形阵列")
            layout.operator("object.jinzhao_curve_array", text="曲线阵列")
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


_CLASSES = (OHOS_OT_snapshot, OHOS_OT_open_copy, OHOS_OT_quad_patch, OHOS_OT_mesh_mode,
            MESH_OT_jinzhao_sculpt_mask044, OHOS_MT_sculpt_mask044, OBJECT_OT_jinzhao_retopo044,
            OHOS_OT_brush044, OHOS_MT_brush044,
            OBJECT_OT_jinzhao_pencil047, OHOS_MT_pencil047,
            SCENE_OT_jinzhao_rigid048, SCENE_OT_jinzhao_restore_rigid048,
            SCENE_OT_jinzhao_cloth048, SCENE_OT_jinzhao_restore_cloth048,
            SCENE_OT_jinzhao_rig049, SCENE_OT_jinzhao_restore_rig049,
            MESH_OT_jinzhao_weights049,
            SCENE_OT_jinzhao_motion0410, SCENE_OT_jinzhao_restore_motion0410,
            ANIM_OT_jinzhao_timing0410, OHOS_MT_timing0410,
            ANIM_OT_jinzhao_preview0410, OHOS_MT_preview0410,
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
        _timing_register0410()
        _bind_key()
        bpy.app.timers.register(_heartbeat, first_interval=0.8, persistent=True)
    except Exception:
        unregister()
        raise
    print("OHOS_MODELING", VERSION, "registered")


def unregister():
    global _hook
    _timing_unregister0410()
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
