# SPDX-License-Identifier: GPL-3.0-or-later
"""Bridge explicitly imported HarmonyOS documents to native Blender operators."""
import bpy
import re
import time
from pathlib import Path

_ACTIONS = {'blend':'Open', 'obj':'Import', 'stl':'Import',
            'png':'Apply', 'jpg':'Apply', 'jpeg':'Apply', 'exr':'Apply'}


if getattr(bpy.app.build_options, 'image_webp', False):
    _ACTIONS['webp'] = 'Apply'


def _check_webp(path):
    size = path.stat().st_size
    if not 26 <= size <= 64 * 1024 * 1024:
        raise ValueError('Invalid WebP size')
    def le(b):
        return int.from_bytes(b, 'little')
    with path.open('rb') as f:
        header = f.read(12)
        if header[:4] != b'RIFF' or header[8:] != b'WEBP' or le(header[4:8])+8 != size:
            raise ValueError('Invalid WebP')
        width = height = flags = 0
        image = alpha = False
        for i in range(10):
            if f.tell() == size:
                break
            h = f.read(8)
            tag, n = h[:4], le(h[4:])
            end = f.tell() + n + n % 2
            if len(h) != 8 or not n or end > size:
                raise ValueError('Invalid WebP chunk')
            d = f.read(min(n, 10))
            if len(d) != min(n, 10):
                raise ValueError('Short WebP')
            if tag == b'VP8X' and i == 0 and n == 10:
                flags = d[0]
                if le(d[:4]) & 0xffffffc3:
                    raise ValueError('Animated or reserved WebP')
                width, height = le(d[4:7])+1, le(d[7:])+1
            elif tag == b'ALPH' and not image and not alpha and flags & 16 and n > 1:
                alpha = True
            elif tag in {b'VP8 ',b'VP8L'}:
                if image or (i and not width):
                    raise ValueError('Unexpected WebP frame')
                if tag == b'VP8 ':
                    if (n <= 10 or d[0]&1 or d[3:6] != bytes.fromhex('9d012a')
                            or (le(d[:3]) >> 5)+10 > n or alpha != bool(flags & 16)):
                        raise ValueError('Invalid VP8')
                    w,y = le(d[6:8]) & 16383, le(d[8:10]) & 16383
                else:
                    if alpha or n <= 5 or d[0] != 47 or d[4] & 224:
                        raise ValueError('Invalid VP8L')
                    dims = le(d[1:5])
                    w,y = 1+(dims & 16383), 1+((dims >> 14)&16383)
                if not w or not y or w*y > 16777216 or (width and (width,height) != (w,y)):
                    raise ValueError('Unsupported WebP size')
                image = True
            elif not width or tag not in {b'ICCP',b'EXIF',b'XMP '}:
                raise ValueError('Not a static WebP')
            f.seek(end)
        if not image or f.tell() != size:
            raise ValueError('Incomplete WebP')
    return w, y


def resolve_copy(token):
    from zz_ohos_modeling import projects
    webp = 'webp' in _ACTIONS and re.fullmatch(r'Import-0312_[a-zA-Z0-9_-]{6}/source\.webp', token)
    if not webp and not re.fullmatch(r'Import-[a-zA-Z0-9_-]+/source\.(blend|obj|stl|png|jpg|jpeg|exr)', token):
        raise ValueError("Choose a document from System Imports")
    base = Path(projects())
    path = base / token
    if (path.parent.is_symlink() or path.is_symlink() or not path.is_file()
            or path.resolve().parent.parent != base.resolve() or not path.stat().st_size):
        raise ValueError("Missing or invalid import")
    if webp:
        _check_webp(path)
    if path.suffix in {'.png', '.jpg', '.jpeg'}:
        with path.open('rb') as f:
            header = f.read(8)
        magic = bytes.fromhex('89504e470d0a1a0a' if path.suffix == '.png' else 'ffd8ff')
        if not header.startswith(magic):
            raise ValueError("Image contents do not match the selected format")
    if path.suffix == '.exr':
        if not getattr(bpy.app.build_options, 'image_openexr', False):
            raise ValueError("This 今朝3D build has no OpenEXR support")
        if not re.fullmatch(r'Import-0312_[a-zA-Z0-9_-]{6}/source\.exr', token):
            raise ValueError("Choose a standalone EXR from System Imports")
        if not 128 <= path.stat().st_size <= 256 * 1024 * 1024:
            raise ValueError("Invalid EXR size")
        with path.open('rb') as f:
            if f.read(8) not in (bytes.fromhex('762f310102000000'), bytes.fromhex('762f310102040000')):
                raise ValueError("Choose a single-part scanline EXR")
    return path


def documents():
    from zz_ohos_modeling import projects
    base = Path(projects())
    records = []
    if base.is_dir():
        for folder in base.glob('Import-*'):
            if folder.is_symlink() or not folder.is_dir():
                continue
            for item in folder.glob('source.*'):
                token = item.relative_to(base).as_posix()
                try:
                    path = resolve_copy(token)
                    records.append((path.stat().st_mtime_ns, token))
                except (ValueError, OSError):
                    continue
    return sorted(records, reverse=True)


def validate_obj_copy(path):
    """Validate the same flat OBJ package in both Open System Import and Import OBJ."""
    from zz_ohos_exchange0312 import dependencies, _lines
    assets = dependencies(path)
    declared = {}
    for item in assets:
        if item.suffix.lower() == '.mtl':
            for key, name in _lines(item):
                if key != 'newmtl':
                    continue
                if not name or name in declared:
                    raise ValueError('Duplicate or empty material name')
                declared[name] = item.name
    for key, name in _lines(path):
        if key == 'usemtl' and name not in declared:
            raise ValueError('Missing material definition for ' + name[:64] +
                             '. Check mtllib and select the matching MTL with the OBJ.')
    if path.parent.name.startswith('Import-0312_'):
        expected = {path, *assets}
        for entry in path.parent.iterdir():
            if entry not in expected:
                raise ValueError('Select only the referenced OBJ, MTL and image files')


class OHOS_OT_use_import0310(bpy.types.Operator):
    bl_idname = 'ohos.use_import0310'
    bl_label = "Use System Import"
    token: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        if self.token.endswith('.blend'):
            return context.window_manager.invoke_confirm(
                self, event, title="Open imported project?",
                message="Unsaved edits will be copied before replacing this scene.",
                confirm_text="Open")
        return self.execute(context)

    def execute(self, context):
        try:
            path = resolve_copy(self.token)
            ext = path.suffix
            if ext == '.blend':
                with path.open('rb') as f:
                    header = f.read(12)
                if len(header)<12 or not header.startswith((b'BLENDER',bytes.fromhex('1f8b'),bytes.fromhex('28b52ffd'))):
                    raise ValueError('Unrecognized project')
                from zz_ohos_paint_save0313 import check_clean
                check_clean(opening=True)
                if bpy.data.is_dirty:
                    from zz_ohos_modeling import snapshot
                    snapshot('BeforeOpen')
                return bpy.ops.wm.open_mainfile('EXEC_DEFAULT',filepath=str(path),
                    load_ui=False, use_scripts=False, display_file_selector=False)
            if ext in {'.obj','.stl'}:
                if context.mode != 'OBJECT':
                    raise ValueError("Switch to Object Mode before importing geometry")
                if ext == '.obj':
                    validate_obj_copy(path)
                    from zz_ohos_exchange0312 import import_obj_copy
                    return import_obj_copy(path)
                return bpy.ops.wm.stl_import('EXEC_DEFAULT',filepath=str(path))
            return bpy.ops.ohos.load_texture0310('EXEC_DEFAULT',filepath=str(path))
        except Exception as exc:
            self.report({'ERROR'},str(exc))
            return {'CANCELLED'}


class OHOS_MT_imports0310(bpy.types.Menu):
    bl_idname = 'OHOS_MT_imports0310'
    bl_label = "System Imports"

    def draw(self,context):
        layout = self.layout
        layout.operator_context = 'INVOKE_DEFAULT'
        layout.label(text="Choose file with Ctrl Alt Shift I")
        for stamp,token in documents():
            ext = token.rsplit('.',1)[1]
            when = time.strftime('%m-%d %H:%M:%S',time.localtime(stamp/1e9))
            short = token.split('/')[0][7:]
            label = f"{_ACTIONS[ext]} {ext.upper()}   {when}   {short}"
            layout.operator('ohos.use_import0310',text=label).token = token


def menu(self,context):
    self.layout.menu('OHOS_MT_imports0310',icon='FILE_FOLDER')


def register():
    bpy.utils.register_class(OHOS_OT_use_import0310)
    bpy.utils.register_class(OHOS_MT_imports0310)
    bpy.types.TOPBAR_MT_file.append(menu)


def unregister():
    bpy.types.TOPBAR_MT_file.remove(menu)
    bpy.utils.unregister_class(OHOS_MT_imports0310)
    bpy.utils.unregister_class(OHOS_OT_use_import0310)
