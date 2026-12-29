# SPDX-License-Identifier: GPL-3.0-or-later
"""Add an editable UV plane with a procedural checker material."""
import bpy


class MESH_OT_uv_card0310(bpy.types.Operator):
    bl_idname = "mesh.uv_card0310"
    bl_label = "UV Checker Plane"
    bl_description = "Add a plane with editable UVs and a procedural checker material"
    bl_options = {'REGISTER', 'UNDO'}

    scale: bpy.props.FloatProperty(name="Tiles", default=8, min=1, max=128)

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and context.collection and context.collection.is_editable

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
        mesh = bpy.data.meshes.new("UV Checker")
        obj = mat = None
        try:
            mesh.from_pydata([(-1,-1,0), (1,-1,0), (1,1,0), (-1,1,0)], [], [(0,1,2,3)])
            uv = mesh.uv_layers.new(name="UVMap")
            for loop in mesh.loops:
                x, y, _ = mesh.vertices[loop.vertex_index].co
                uv.data[loop.index].uv = ((x+1)/2, (y+1)/2)
            mat = bpy.data.materials.new("UV Checker")
            mat.use_nodes = True
            tree = mat.node_tree
            shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
            coords = tree.nodes.new("ShaderNodeUVMap")
            coords.uv_map = uv.name
            checker = tree.nodes.new("ShaderNodeTexChecker")
            coords.location = (shader.location.x-540, shader.location.y)
            checker.location = (shader.location.x-280, shader.location.y)
            checker.inputs["Scale"].default_value = self.scale
            checker.inputs["Color1"].default_value = (0.025,0.09,0.28,1)
            checker.inputs["Color2"].default_value = (1,0.57,0.12,1)
            tree.links.new(coords.outputs["UV"], checker.inputs["Vector"])
            tree.links.new(checker.outputs["Color"], shader.inputs["Base Color"])
            mesh.materials.append(mat)
            obj = bpy.data.objects.new("UV Checker", mesh)
            obj.location = context.scene.cursor.location
            context.collection.objects.link(obj)
            # Initialize the new base in sibling layers while the object is unselected.
            for sibling in context.scene.view_layers:
                if sibling != context.view_layer:
                    _ = sibling.objects.active
            obj.select_set(True)
            context.view_layer.objects.active = obj
        except Exception as exc:
            if obj is not None:
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
            if mat is not None:
                bpy.data.materials.remove(mat)
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        for other in previous:
            other.select_set(False)
        return {'FINISHED'}


def menu(self, context):
    if MESH_OT_uv_card0310.poll(context):
        self.layout.operator("mesh.uv_card0310", icon='MESH_PLANE')


def register():
    bpy.utils.register_class(MESH_OT_uv_card0310)
    bpy.types.VIEW3D_MT_mesh_add.append(menu)


def unregister():
    bpy.types.VIEW3D_MT_mesh_add.remove(menu)
    bpy.utils.unregister_class(MESH_OT_uv_card0310)
