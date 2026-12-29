# SPDX-License-Identifier: GPL-3.0-or-later
"""Smart UV projection on a separate active layer, without changing render UVs."""
import math
import bpy
import bmesh


def project(context, angle, margin):
    obj = context.edit_object
    if context.mode != 'EDIT_MESH' or len(context.objects_in_mode) != 1:
        raise ValueError("Edit one mesh at a time")
    mesh = obj.data
    if mesh.users != 1 or mesh.library or mesh.override_library or not mesh.is_editable:
        raise ValueError("Use a local single-user mesh")
    bm = bmesh.from_edit_mesh(mesh)
    count = sum(f.select and not f.hide and f.calc_area()>0 for f in bm.faces)
    if not count:
        raise ValueError("Select visible faces with nonzero area")
    layers = mesh.uv_layers
    original = layers.active_index
    previous = len(layers)
    if not bpy.ops.uv.smart_project.poll():
        raise ValueError("Use the 3D View in Edit Mode")
    if bpy.ops.mesh.uv_texture_add() != {'FINISHED'}:
        raise ValueError("Cannot create UV map")
    try:
        if len(layers)!=previous+1 or layers.active_index!=previous:
            raise RuntimeError("New UV map is not active")
        result = bpy.ops.uv.smart_project(angle_limit=angle, island_margin=margin)
        if result != {'FINISHED'}:
            raise RuntimeError("Projection cancelled")
        return layers.active.name
    except Exception:
        if len(layers)==previous+1:
            layers.active_index=previous
            bpy.ops.mesh.uv_texture_remove()
        if previous:
            layers.active_index=original
        raise


class OHOS_OT_project0310(bpy.types.Operator):
    bl_idname = 'ohos.project0310'
    bl_label = "Smart UV Project to New Map"
    bl_description = "Project selected faces on a new UV map and keep the original map"
    bl_options = {'REGISTER','UNDO'}
    angle: bpy.props.FloatProperty(name='Angle Limit',subtype='ANGLE',
        default=math.radians(66),min=math.radians(1),max=math.radians(89))
    margin: bpy.props.FloatProperty(name='Island Margin',default=0.02,min=0,max=0.5)

    @classmethod
    def poll(cls,context):
        return context.mode=='EDIT_MESH'

    def execute(self,context):
        try:
            name=project(context,self.angle,self.margin)
        except Exception as exc:
            self.report({'ERROR'},str(exc))
            return {'CANCELLED'}
        self.report({'INFO'},'Projected UVs on '+name)
        return {'FINISHED'}


def menu(self,context):
    self.layout.operator('ohos.project0310')


def register():
    bpy.utils.register_class(OHOS_OT_project0310)
    bpy.types.VIEW3D_MT_uv_map.append(menu)


def unregister():
    bpy.types.VIEW3D_MT_uv_map.remove(menu)
    bpy.utils.unregister_class(OHOS_OT_project0310)
