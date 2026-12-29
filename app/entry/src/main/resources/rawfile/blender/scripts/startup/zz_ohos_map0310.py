# SPDX-License-Identifier: GPL-3.0-or-later
"""Add a data texture to a separate copy of the active material."""
from pathlib import Path
import bpy


def attach(obj, filepath, channel, strength, distance=0.001):
    path = Path(bpy.path.abspath(filepath))
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Choose an existing texture")
    if channel not in {'ROUGHNESS','NORMAL','HEIGHT'}:
        raise ValueError("Unknown channel")
    if (not obj or obj.type!='MESH' or obj.mode!='OBJECT' or obj.data.users!=1
            or not obj.is_editable or not obj.data.is_editable or obj.override_library
            or obj.data.override_library or obj.library or obj.data.library):
        raise ValueError("Choose a local single-user mesh in Object Mode")
    uv = obj.data.uv_layers.active
    old = obj.active_material
    if uv is None or not old or not old.use_nodes or old.library or old.override_library:
        raise ValueError("Choose a local node material and an active UV map")
    mat = old.copy()
    image = None
    try:
        tree = mat.node_tree
        outputs = [n for n in tree.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output]
        if len(outputs)!=1 or not outputs[0].inputs['Surface'].is_linked:
            raise ValueError("Choose one connected material output")
        shader = outputs[0].inputs['Surface'].links[0].from_node
        if shader.type!='BSDF_PRINCIPLED':
            raise ValueError("Connect a Principled BSDF directly to the output")
        socket = shader.inputs['Roughness' if channel=='ROUGHNESS' else 'Normal']
        if socket.is_linked:
            raise ValueError("This input is already connected")
        from zz_ohos_texture0310 import load_still
        image = load_still(path)
        image.colorspace_settings.name='Non-Color'
        y = min(n.location.y for n in tree.nodes)-580
        x = shader.location.x
        coord = tree.nodes.new('ShaderNodeUVMap')
        coord.uv_map = uv.name
        coord.location = (x-920,y)
        tex = tree.nodes.new('ShaderNodeTexImage')
        tex.image = image
        tex.location = (x-660,y)
        tree.links.new(coord.outputs['UV'],tex.inputs['Vector'])
        out = tex.outputs['Color']
        if channel!='ROUGHNESS':
            normal = channel=='NORMAL'
            node = tree.nodes.new('ShaderNodeNormalMap' if normal else 'ShaderNodeBump')
            node.location = (x-290,y)
            if normal:
                node.uv_map=uv.name
            else:
                node.inputs['Distance'].default_value=distance
            node.inputs['Strength'].default_value=strength
            tree.links.new(out,node.inputs['Color' if normal else 'Height'])
            out=node.outputs['Normal']
        tree.links.new(out,socket)
        obj.active_material=mat
    except Exception:
        if not mat.users:
            bpy.data.materials.remove(mat)
        if image is not None and not image.users:
            bpy.data.images.remove(image)
        raise


class OHOS_OT_map0310(bpy.types.Operator):
    bl_idname='ohos.map0310'
    bl_label='Add Material Map'
    bl_description='Link an external texture to a copy of the active material'
    bl_options={'REGISTER','UNDO'}
    filepath: bpy.props.StringProperty(subtype='FILE_PATH',options={'SKIP_SAVE','PATH_SUPPORTS_BLEND_RELATIVE'})
    filter_glob: bpy.props.StringProperty(default='*.png;*.jpg;*.jpeg' + (';*.exr' if getattr(bpy.app.build_options, 'image_openexr', False) else '') + (';*.webp' if getattr(bpy.app.build_options, 'image_webp', False) else ''),options={'HIDDEN'})
    channel: bpy.props.EnumProperty(name='Channel',items=[
        ('ROUGHNESS','Roughness','Linear roughness'),
        ('NORMAL','Normal','Tangent space normal map'),
        ('HEIGHT','Height','Grayscale bump map')])
    strength: bpy.props.FloatProperty(name='Strength',min=0,max=1,default=0.5)
    distance: bpy.props.FloatProperty(name='Bump Distance',subtype='DISTANCE',
        min=0,soft_max=0.1,default=0.001,precision=4)

    def draw(self,context):
        self.layout.prop(self,'channel')
        if self.channel!='ROUGHNESS':
            self.layout.prop(self,'strength')
        if self.channel=='HEIGHT':
            self.layout.prop(self,'distance')

    @classmethod
    def poll(cls,context):
        obj=context.active_object
        return bool(context.mode=='OBJECT' and obj and obj.type=='MESH' and obj.active_material)

    def invoke(self,context,event):
        obj=context.active_object
        self._target=(obj.as_pointer(),obj.active_material_index,obj.active_material.as_pointer())
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self,context):
        try:
            if not self.poll(context):
                raise ValueError("Choose a mesh material")
            obj=context.active_object
            key=(obj.as_pointer(),obj.active_material_index,obj.active_material.as_pointer())
            if getattr(self,'_target',key)!=key:
                raise ValueError("Material selection changed")
            attach(obj,self.filepath,self.channel,self.strength,self.distance)
            self.report({'INFO'}, '已引用外部贴图，请保留源文件')
        except Exception as exc:
            self.report({'ERROR'},str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


def menu(self,context):
    row=self.layout.row()
    row.operator_context='INVOKE_DEFAULT'
    row.operator('ohos.map0310',icon='MATERIAL')


def register():
    bpy.utils.register_class(OHOS_OT_map0310)
    bpy.types.VIEW3D_MT_object.append(menu)


def unregister():
    bpy.types.VIEW3D_MT_object.remove(menu)
    bpy.utils.unregister_class(OHOS_OT_map0310)
