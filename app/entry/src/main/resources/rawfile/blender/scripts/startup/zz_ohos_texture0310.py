# SPDX-License-Identifier: GPL-3.0-or-later
"""Load a still texture using Blender's file browser and bind it to the active UVs."""
from pathlib import Path
import bpy

_EXR = bool(getattr(bpy.app.build_options, 'image_openexr', False))
_WEBP = bool(getattr(bpy.app.build_options, 'image_webp', False))
_FILTER = '*.png;*.jpg;*.jpeg' + (';*.exr' if _EXR else '') + (';*.webp' if _WEBP else '')


def load_still(path):
    # Explicit filename only. A numbered file means that one frame, never a sequence.
    exr = path.suffix.lower() == '.exr'
    webp = path.suffix.lower() == '.webp'
    if webp:
        if not _WEBP:
            raise ValueError("This 今朝3D build has no WebP support")
        from zz_ohos_imports0310 import _check_webp
        try:
            dimensions = _check_webp(path)
        except ValueError as exc:
            raise ValueError("Choose a valid static WebP image: " + str(exc)) from exc
    elif exr:
        if not _EXR:
            raise ValueError("This 今朝3D build has no OpenEXR support")
        with path.open('rb') as source:
            if source.read(4) != bytes.fromhex('762f3101'):
                raise ValueError("Invalid OpenEXR file")
    elif path.suffix.lower() not in {'.png', '.jpg', '.jpeg'}:
        raise ValueError("Choose a still image matching " + _FILTER)
    else:
        with path.open('rb') as source:
            header = source.read(12)
        if header[:4] == b'RIFF' and header[8:12] == b'WEBP':
            raise ValueError("WebP images need a .webp filename")
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        if webp and tuple(image.size) != dimensions:
            raise ValueError("WebP dimensions do not match the frame header")
        if webp and (image.file_format != 'WEBP' or image.type != 'IMAGE' or image.is_float
                     or image.is_multiview or image.is_stereo_3d):
            raise ValueError("Choose a static WebP image")
        if not webp and image.file_format == 'WEBP':
            raise ValueError("WebP images need a .webp filename")
        if exr and (image.type == 'MULTILAYER' or image.is_multiview or image.is_stereo_3d):
            raise ValueError("Choose a single-layer, single-view EXR")
        if image.source != 'FILE' or min(image.size) < 1:
            raise ValueError("Cannot decode still texture")
        if exr and (image.type != 'IMAGE' or image.file_format != 'OPEN_EXR'
                    or not image.is_float):
            raise ValueError("Choose a single-layer, single-view floating point EXR")
        # Retain Blender's detected input color space. Data maps override it separately.
        return image
    except Exception:
        if not image.users:
            bpy.data.images.remove(image)
        raise


def load_texture(context, filepath):
    from zz_ohos_image0310 import assign_image
    path = Path(bpy.path.abspath(filepath))
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Choose an existing image file")
    image = load_still(path)
    try:
        return assign_image(context, image)
    except Exception:
        if not image.users:
            bpy.data.images.remove(image)
        raise


class OHOS_OT_load_texture0310(bpy.types.Operator):
    bl_idname = 'ohos.load_texture0310'
    bl_label = "Load UV Texture"
    bl_description = "Link an external image to the active mesh or selected faces (" + _FILTER + ")"
    bl_options = {'REGISTER', 'UNDO'}
    filepath: bpy.props.StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE','PATH_SUPPORTS_BLEND_RELATIVE'})
    filter_glob: bpy.props.StringProperty(default=_FILTER, options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return bool(obj and obj.type == 'MESH' and context.mode in {'OBJECT','EDIT_MESH'})

    def invoke(self, context, event):
        self._target = (context.active_object.as_pointer(), context.mode)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            if not self.poll(context):
                raise ValueError("Activate a mesh first")
            current = (context.active_object.as_pointer(), context.mode)
            if getattr(self, '_target', current) != current:
                raise ValueError("Active object or mode changed while choosing a texture")
            count = load_texture(context, self.filepath)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"已为 {count} 个面引用外部贴图，请保留源文件")
        return {'FINISHED'}


def draw_menu(self, context):
    if OHOS_OT_load_texture0310.poll(context):
        row = self.layout.row()
        row.operator_context = 'INVOKE_DEFAULT'
        row.operator("ohos.load_texture0310", icon='FILE_IMAGE')


menus = (bpy.types.VIEW3D_MT_object, bpy.types.VIEW3D_MT_edit_mesh_faces)


def register():
    bpy.utils.register_class(OHOS_OT_load_texture0310)
    for menu in menus:
        menu.append(draw_menu)


def unregister():
    for menu in reversed(menus):
        menu.remove(draw_menu)
    bpy.utils.unregister_class(OHOS_OT_load_texture0310)
