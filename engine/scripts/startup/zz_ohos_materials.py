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


def _controls(layout, compact):
    row = layout
    for index, (choice, label, _) in enumerate(_CHOICES):
        if compact and index % 2 == 0:
            row = layout.row(align=True)
        row.operator('ohos.material_assign', text=label).choice = choice


class OHOS_MT_materials(bpy.types.Menu):
    bl_label = "OHOS Materials"

    def draw(self, context):
        _controls(self.layout, False)


class OHOS_PT_materials(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_label = "Materials"
    bl_category = "OHOS"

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
        for cls in (OHOS_OT_material_assign, OHOS_MT_materials, OHOS_PT_materials):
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
