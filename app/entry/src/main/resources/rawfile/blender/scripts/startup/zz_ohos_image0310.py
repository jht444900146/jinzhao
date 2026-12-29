# SPDX-License-Identifier: GPL-3.0-or-later
"""Assign an existing image through an explicit UV map on the active mesh."""
import bpy
import bmesh


def assign_image(context, image):
    from zz_ohos_materials import _Target
    obj = context.active_object
    edit = context.mode == 'EDIT_MESH'
    if not obj or obj.type != 'MESH' or not (edit or context.mode == 'OBJECT'):
        raise ValueError("Activate a mesh in Object or Edit Mode")
    # Packed images can be lazy after reopening a project.
    if (not image or image.source not in {'FILE', 'GENERATED'}
            or not (image.has_data or image.packed_file)):
        raise ValueError("Choose a loaded still image")
    mesh = obj.data
    bm = bmesh.from_edit_mesh(mesh) if edit else None
    uv = (bm.loops.layers.uv.active if edit
          else mesh.uv_layers.active)
    if uv is None:
        raise ValueError("Create a UV map on the active mesh first")
    uv_name = uv.name
    target = _Target(obj, edit)
    if not target.before:
        raise ValueError("Select visible faces on the active mesh")
    mat = bpy.data.materials.new("UV " + image.name)
    try:
        mat.use_nodes = True
        tree = mat.node_tree
        shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
        tex = tree.nodes.new('ShaderNodeTexImage')
        tex.image = image
        tex.location = (shader.location.x-370, shader.location.y)
        coord = tree.nodes.new('ShaderNodeUVMap')
        coord.uv_map = uv_name
        coord.location = (shader.location.x-640, shader.location.y)
        tree.links.new(coord.outputs['UV'], tex.inputs['Vector'])
        tree.links.new(tex.outputs['Color'], shader.inputs['Base Color'])
        try:
            target.apply(mat)
        except Exception:
            target.restore()
            raise
    except Exception:
        if not mat.users:
            bpy.data.materials.remove(mat)
        raise
    return len(target.before)


class OHOS_OT_uv_image0310(bpy.types.Operator):
    bl_idname = 'ohos.uv_image0310'
    bl_label = "Assign UV Image"
    bl_description = "Use a loaded image on the active mesh or its selected faces"
    bl_options = {'REGISTER', 'UNDO'}
    image_name: bpy.props.StringProperty(name="Image")

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return bool(obj and obj.type == 'MESH' and context.mode in {'OBJECT','EDIT_MESH'})

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop_search(self, "image_name", bpy.data, "images")
        self.layout.label(text="Selected faces" if context.mode == 'EDIT_MESH' else "All faces of active mesh")

    def execute(self, context):
        try:
            count = assign_image(context, bpy.data.images.get(self.image_name))
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Assigned image to {count} faces")
        return {'FINISHED'}


def _alpha_source(obj):
    """Validate the whole operation before creating one link in the active material."""
    if not obj or obj.type != 'MESH' or obj.mode != 'OBJECT' or not obj.select_get():
        raise ValueError("Select an active mesh in Object Mode")
    mat = obj.active_material
    if not mat or not mat.use_nodes or not mat.node_tree:
        raise ValueError("Choose a node material")
    tree = mat.node_tree
    if (obj.data.users != 1 or mat.users != 1 or
            any(x.library or x.override_library or not x.is_editable for x in (obj, obj.data, mat))):
        raise ValueError("Use a local single-user mesh and material")
    if tree.animation_data or mat.animation_data:
        raise ValueError("Inspect animated inputs in the Shader Editor")
    outputs = [n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL']
    if len(outputs) != 1 or not outputs[0].is_active_output or outputs[0].mute:
        raise ValueError("Expected one active Material Output")

    def direct(socket, kind, port):
        if len(socket.links) != 1:
            raise ValueError("Expected a direct link to " + socket.name)
        link = socket.links[0]
        node = link.from_node
        if (node.type != kind or node.mute or not link.is_valid or link.is_muted or
                node.outputs.get(port) != link.from_socket or len(link.from_socket.links) != 1):
            raise ValueError("Expected a direct, unshared " + port + " link")
        return node

    shader = direct(outputs[0].inputs['Surface'], 'BSDF_PRINCIPLED', 'BSDF')
    tex = direct(shader.inputs['Base Color'], 'TEX_IMAGE', 'Color')
    target = shader.inputs['Alpha']
    source = tex.outputs['Alpha']
    if target.is_linked or source.is_linked:
        raise ValueError("An Alpha socket is already connected")
    if not source.enabled or not target.enabled or target.default_value != 1.0:
        raise ValueError("Keep the existing Alpha setting or reset it to 1")
    image = tex.image
    if (not image or image.source != 'FILE' or image.type != 'IMAGE' or image.is_multiview or
            image.is_stereo_3d or image.alpha_mode not in {'STRAIGHT', 'PREMUL'} or
            (image.file_format not in {'PNG', 'OPEN_EXR'} and not (
                image.file_format == 'WEBP' and getattr(bpy.app.build_options, 'image_webp', False))) or min(image.size) < 1 or
            image.channels != 4 or image.depth != (128 if image.is_float else 32) or
            image.colorspace_settings.is_data):
        raise ValueError("Choose a readable supported RGBA base color")
    return tree, source, target


def connect_alpha0315(obj):
    tree, source, target = _alpha_source(obj)
    try:
        link = tree.links.new(source, target, verify_limits=False)
        if not link or not link.is_valid or link.is_muted or len(target.links) != 1 or target.links[0] != link:
            raise RuntimeError("Cannot connect image Alpha")
    except Exception:
        # Both sockets were unlinked at entry. Never remove other user connections.
        for added in list(target.links):
            if added.from_socket == source:
                tree.links.remove(added)
        raise


class OHOS_OT_connect_alpha0315(bpy.types.Operator):
    bl_idname = 'ohos.connect_alpha0315'
    bl_label = "Connect Image Alpha"
    bl_description = "Connect the base color image to Principled Alpha on the active material. Keep render settings"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return bool(obj and obj.type == 'MESH' and context.mode == 'OBJECT' and obj.active_material)

    def execute(self, context):
        try:
            connect_alpha0315(context.active_object)
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}



def draw_menu(self, context):
    if OHOS_OT_uv_image0310.poll(context):
        row = self.layout.row()
        row.operator_context = 'INVOKE_DEFAULT'
        row.operator("ohos.uv_image0310", icon='IMAGE_DATA')
    if OHOS_OT_connect_alpha0315.poll(context):
        self.layout.operator("ohos.connect_alpha0315", icon='NODETREE')


menus = (bpy.types.VIEW3D_MT_object, bpy.types.VIEW3D_MT_edit_mesh_faces)


def register():
    bpy.utils.register_class(OHOS_OT_uv_image0310)
    bpy.utils.register_class(OHOS_OT_connect_alpha0315)
    for menu in menus:
        menu.append(draw_menu)


def unregister():
    for menu in reversed(menus):
        menu.remove(draw_menu)
    bpy.utils.unregister_class(OHOS_OT_connect_alpha0315)
    bpy.utils.unregister_class(OHOS_OT_uv_image0310)

