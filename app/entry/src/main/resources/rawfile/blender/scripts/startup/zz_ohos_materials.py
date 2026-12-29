# SPDX-License-Identifier: GPL-2.0-or-later
"""New native Blender tools for the Assign / Red / Blue / Green commands.
This module runs inside Blender's UI thread and does not use the old JSON bridge.
"""
from array import array
import hashlib

import bmesh
import bpy


_COLORS = {
    'RED': (0.82, 0.035, 0.02, 1.0),
    'BLUE': (0.02, 0.12, 0.85, 1.0),
    'GREEN': (0.03, 0.58, 0.09, 1.0),
}
_CHOICES = (
    ('ASSIGN', "Assign", "Use the active object's current material"),
    ('RED', "Red", "Use a red material"),
    ('BLUE', "Blue", "Use a blue material"),
    ('GREEN', "Green", "Use a green material"),
)
_TAG = "ohos_material_preset_v1"
_NODE_TAG = "ohos_default_shader_v1"
_registered = []
_menus = []


def _shader_signature(tree):
    """Recognize only our untouched Blender 5 default shader pair."""
    if tree.animation_data or len(tree.nodes) != 2 or len(tree.links) != 1:
        return None
    link = tree.links[0]
    shader, output = link.from_node, link.to_node
    if (shader.type != 'BSDF_PRINCIPLED' or output.type != 'OUTPUT_MATERIAL'
            or link.to_socket.identifier != 'Surface' or link.is_muted
            or shader.mute or output.mute or not output.is_active_output):
        return None
    values = [shader.distribution, shader.subsurface_method, output.target]
    for socket in shader.inputs:
        value = socket.default_value
        values.append((socket.identifier, tuple(value) if hasattr(value, '__len__') else value))
    return hashlib.sha256(repr(values).encode()).hexdigest()


def _unchanged_shader(mat):
    if bpy.app.version < (5, 0, 0):
        return not mat.use_nodes and mat.node_tree is None
    signature = mat.get(_NODE_TAG)
    return bool(signature and mat.node_tree and signature == _shader_signature(mat.node_tree))


def _material(context, choice):
    if choice == 'ASSIGN':
        active = context.active_object
        if not active or active.type != 'MESH' or active.active_material is None:
            raise ValueError("Select a mesh with an active material, or choose a color")
        return active.active_material, False
    color = _COLORS[choice]
    # Never change a material in place. Reuse only a matching, unmodified color.
    for mat in bpy.data.materials:
        if (mat.get(_TAG) == choice and mat.library is None and not mat.animation_data
                and _unchanged_shader(mat)
                and all(abs(a - b) < 1e-6 for a, b in zip(mat.diffuse_color, color))):
            return mat, False
    mat = bpy.data.materials.new("OHOS " + choice.title())
    mat.diffuse_color = color
    if bpy.app.version >= (5, 0, 0) and mat.node_tree:
        shader = next((n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if shader:
            shader.inputs['Base Color'].default_value = color
            signature = _shader_signature(mat.node_tree)
            if signature:
                mat[_NODE_TAG] = signature
    mat[_TAG] = choice
    return mat, True


class _Target:
    """Take an index snapshot before touching any material slots."""
    def __init__(self, obj, edit):
        self.obj = obj
        self.mesh = mesh = obj.data
        self.active = obj.active_material_index
        self.slots = len(mesh.materials)
        self.faces = None
        if edit:
            bm = bmesh.from_edit_mesh(mesh)
            # Wrapped BMFace references expire when their owning Python BMesh is
            # released, notably when processing several edit meshes. Keep only
            # numeric indices. Slot changes never reorder the geometry.
            self.faces = array('i')
            self.before = array('i')
            for i, face in enumerate(bm.faces):
                if face.select and not face.hide:
                    self.faces.append(i)
                    self.before.append(face.material_index)
        else:
            self.before = array('i', [0]) * len(mesh.polygons)
            mesh.polygons.foreach_get("material_index", self.before)
        if len(self.before) and (not obj.is_editable or not mesh.is_editable
                                 or obj.library or mesh.library or mesh.users > 1
                                 or obj.override_library or mesh.override_library):
            raise ValueError("Use a local single-user mesh first: " + obj.name)

    def _set_indices(self, indices):
        if self.faces is None:
            self.mesh.polygons.foreach_set("material_index", indices)
            self.mesh.update()
        else:
            bm = bmesh.from_edit_mesh(self.mesh)
            bm.faces.ensure_lookup_table()
            for i, value in zip(self.faces, indices):
                bm.faces[i].material_index = value
            bmesh.update_edit_mesh(self.mesh, loop_triangles=False, destructive=False)

    def apply(self, mat):
        index = next((i for i, slot in enumerate(self.obj.material_slots)
                      if slot.material == mat), None)
        if index is None:
            # A bare mesh has index 0 on every face. Keep slot zero empty for
            # unselected faces, including hidden faces, when assigning a subset.
            if not self.slots and self.faces is not None:
                self.mesh.materials.append(None)
            index = len(self.mesh.materials)
            self.mesh.materials.append(mat)
            if self.obj.material_slots[index].material != mat:
                raise RuntimeError("Could not bind the new material slot")
        self._set_indices(array('i', [index]) * len(self.before))
        self.obj.active_material_index = index

    def restore(self):
        while len(self.mesh.materials) > self.slots:
            self.mesh.materials.pop(index=len(self.mesh.materials) - 1)
        self._set_indices(self.before)
        self.obj.active_material_index = self.active


def assign(context, choice):
    edit = context.mode == 'EDIT_MESH'
    if not edit and context.mode != 'OBJECT':
        raise ValueError("Switch to Object or Edit Mode first")
    objects = context.objects_in_mode if edit else context.selected_objects
    targets = [_Target(obj, edit) for obj in objects if obj.type == 'MESH']
    targets = [t for t in targets if t.before]
    if not targets:
        raise ValueError("Select visible faces" if edit else "Select a mesh with faces")
    mat, created = _material(context, choice)
    changed = []
    try:
        for target in targets:
            changed.append(target)
            target.apply(mat)
    except Exception:
        for target in reversed(changed):
            target.restore()
        if created and not mat.users:
            bpy.data.materials.remove(mat)
        raise
    return len(targets), sum(len(t.before) for t in targets)


class OHOS_OT_material_assign(bpy.types.Operator):
    bl_idname = 'ohos.material_assign'
    bl_label = "Assign Material"
    bl_description = "Assign to selected meshes or selected visible faces in Edit Mode"
    bl_options = {'REGISTER', 'UNDO'}
    choice: bpy.props.EnumProperty(name="Material", items=_CHOICES, default='ASSIGN')

    @classmethod
    def poll(cls, context):
        return context.mode in {'EDIT_MESH', 'OBJECT'}

    def execute(self, context):
        try:
            count, faces = assign(context, self.choice)
        except (RuntimeError, ValueError, TypeError, IndexError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "Assigned to %d face(s) on %d mesh(es)" % (faces, count))
        return {'FINISHED'}


_SURFACES045 = (
    ('STONE', "花岗石", "细颗粒石材"),
    ('COPPER', "锤纹铜", "金属表面和凹凸纹理"),
    ('WOOD', "木纹", "受扰动的同心年轮"),
)


def _nodes045(mat, style, scale, bump):
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    tree = mat.node_tree
    if tree is None:
        raise ValueError("此版本无法创建材质节点")
    palette = {
        'STONE': ((0.035, 0.045, 0.065, 1), (0.70, 0.76, 0.82, 1), 0.65, 34.0),
        'COPPER': ((0.29, 0.071, 0.025, 1), (0.92, 0.44, 0.24, 1), 0.29, 12.0),
        'WOOD': ((0.105, 0.024, 0.008, 1), (0.59, 0.23, 0.061, 1), 0.42, 4.5),
    }
    dark, light, roughness, frequency = palette[style]
    mat.diffuse_color = tuple(0.5 * (a + b) for a, b in zip(dark, light))
    mat.metallic = float(style == 'COPPER')
    mat.roughness = roughness
    tree.nodes.clear()

    def add(kind, label, x, y):
        node = tree.nodes.new('ShaderNode' + kind)
        node.label = label
        node.location = (x, y)
        return node

    link = tree.links.new
    tex = add('TexCoord', '生成坐标', -940, 220)
    if style == 'WOOD':
        source = add('TexWave', '年轮', -720, 220)
        source.wave_type = 'RINGS'
        source.rings_direction = 'Z'
        source.inputs['Distortion'].default_value = 5.5
    else:
        source = add('TexNoise', '颗粒', -720, 220)
        source.noise_dimensions = '3D'
    source.inputs['Scale'].default_value = scale * frequency
    source.inputs['Detail'].default_value = 4.0 if style == 'STONE' else 2.0
    ramp = add('ValToRGB', '表面颜色', -430, 260)
    ramp.color_ramp.interpolation = 'EASE'
    a, b = ramp.color_ramp.elements
    a.position, b.position = (0.41, 0.59) if style == 'STONE' else (0.25, 0.76)
    a.color, b.color = dark, light
    relief = add('Bump', '微表面凹凸', -390, -100)
    relief.inputs['Strength'].default_value = bump
    relief.inputs['Distance'].default_value = 0.015
    bsdf = add('BsdfPrincipled', '表面', -50, 240)
    bsdf.inputs['Metallic'].default_value = mat.metallic
    bsdf.inputs['Roughness'].default_value = roughness
    out = add('OutputMaterial', '材质输出', 300, 240)
    link(tex.outputs['Generated'], source.inputs['Vector'])
    link(source.outputs['Fac'], ramp.inputs['Fac'])
    link(source.outputs['Fac'], relief.inputs['Height'])
    link(ramp.outputs['Color'], bsdf.inputs['Base Color'])
    link(relief.outputs['Normal'], bsdf.inputs['Normal'])
    link(bsdf.outputs['BSDF'], out.inputs['Surface'])
    tree.nodes.active = ramp
    if len(tree.links) != 6 or not out.is_active_output:
        raise ValueError("无法连接材质输出")


def _surface045(context, style, scale, bump):
    obj = context.active_object
    edit = context.mode == 'EDIT_MESH'
    if not obj or obj.type != 'MESH' or (not edit and context.mode != 'OBJECT'):
        raise ValueError("请先选择一个网格")
    if not obj.select_get() or not obj.visible_get(viewport=context.space_data if context.area and context.area.type == 'VIEW_3D' else None):
        raise ValueError("活动网格必须可见且已选中")
    if edit and (context.edit_object != obj or len(context.objects_in_mode) != 1):
        raise ValueError("请只编辑一个网格")
    if not edit and len(context.selected_objects) != 1:
        raise ValueError("请只选择一个网格")
    if not (0.05 <= scale <= 20.0 and 0.0 <= bump <= 1.0):
        raise ValueError("纹理缩放或凹凸强度超出范围")
    target = _Target(obj, edit)
    if not target.before:
        raise ValueError("请先选择可见面" if edit else "网格没有面")
    if target.slots >= 32767 or any(i < 0 or i >= max(1, target.slots) for i in target.before):
        raise ValueError("请先检查材质槽与面分配")
    title = dict((key, name) for key, name, _ in _SURFACES045)[style]
    mat = bpy.data.materials.new("今朝3D · " + title)
    try:
        _nodes045(mat, style, scale, bump)
        try:
            target.apply(mat)
        except Exception:
            target.restore()
            raise
    except Exception:
        if not mat.users:
            bpy.data.materials.remove(mat)
        raise
    return len(target.before), mat.name


class OHOS_OT_surface045(bpy.types.Operator):
    bl_idname = 'ohos.surface045'
    bl_label = "新建程序材质"
    bl_description = "新建可编辑的着色节点，赋给单个网格或所选可见面。保留原材质槽"
    bl_options = {'REGISTER', 'UNDO'}
    style: bpy.props.EnumProperty(name="纹理", items=_SURFACES045, default='STONE')
    scale: bpy.props.FloatProperty(name="纹理密度", default=1.0, min=0.05, max=20.0)
    bump: bpy.props.FloatProperty(name="凹凸强度", default=0.24, min=0.0, max=1.0)

    @classmethod
    def poll(cls, context):
        return bool(context.mode in {'OBJECT', 'EDIT_MESH'} and context.active_object and context.active_object.type == 'MESH')

    def execute(self, context):
        try:
            faces, name = _surface045(context, self.style, self.scale, self.bump)
        except (RuntimeError, ValueError, TypeError, IndexError, KeyError, AttributeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"{name} 已赋给 {faces} 个面")
        return {'FINISHED'}


class OHOS_MT_surface045(bpy.types.Menu):
    bl_label = "程序材质"

    def draw(self, context):
        for key, title, desc in _SURFACES045:
            self.layout.operator('ohos.surface045', text=title).style = key


def _controls(layout, compact):
    layout.menu("OHOS_MT_surface045", text="程序材质")
    row = layout
    for index, (choice, label, _) in enumerate(_CHOICES):
        if compact and index % 2 == 0:
            row = layout.row(align=True)
        row.operator('ohos.material_assign', text=label).choice = choice


class OHOS_MT_materials(bpy.types.Menu):
    bl_label = "今朝3D 材质"

    def draw(self, context):
        _controls(self.layout, False)


class OHOS_PT_materials(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_label = "Materials"
    bl_category = "今朝3D"

    @classmethod
    def poll(cls, context):
        return context.mode in {'OBJECT', 'EDIT_MESH'}

    def draw(self, context):
        self.layout.label(text="Selected faces" if context.mode == 'EDIT_MESH' else "Selected meshes")
        _controls(self.layout, True)


def _draw_menu(self, context):
    self.layout.menu("OHOS_MT_materials")


def register():
    if _registered:
        return
    try:
        for cls in (OHOS_OT_material_assign, OHOS_OT_surface045, OHOS_MT_surface045, OHOS_MT_materials, OHOS_PT_materials):
            bpy.utils.register_class(cls)
            _registered.append(cls)
        for name in ("VIEW3D_MT_object", "VIEW3D_MT_edit_mesh_faces"):
            menu = getattr(bpy.types, name, None)
            if menu:
                menu.append(_draw_menu)
                _menus.append(menu)
    except Exception:
        unregister()
        raise


def unregister():
    while _menus:
        _menus.pop().remove(_draw_menu)
    while _registered:
        bpy.utils.unregister_class(_registered.pop())


if __name__ == "__main__":
    register()
