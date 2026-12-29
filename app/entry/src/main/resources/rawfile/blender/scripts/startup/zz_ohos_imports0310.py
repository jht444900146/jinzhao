# SPDX-License-Identifier: GPL-3.0-or-later
"""Bridge explicitly imported HarmonyOS documents to native Blender operators."""
import bpy
import re
import time
from pathlib import Path

_ACTIONS = {'blend':'Open', 'obj':'Import', 'stl':'Import',
            'png':'Apply', 'jpg':'Apply', 'jpeg':'Apply', 'exr':'Apply', 'hdr':'环境'}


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


# The document menu reads bounded metadata only. The environment operator
# validates the complete RGBE stream before opening it with the native decoder.
def _check_hdr045(path):
    info = path.stat()
    if info.st_nlink != 1 or not 40 <= info.st_size <= 136 * 1024 * 1024:
        raise ValueError("Invalid HDR file size or linked path")
    with path.open('rb') as f:
        data = f.read(16384 + 104)
    end = data.find(b'\n\n', 0, 16384)
    if end < 0 or re.search(rb'[^\t\n\x20-\x7e]', data[:end]):
        raise ValueError("Invalid Radiance header")
    fields = data[:end].split(b'\n')
    if (fields[0] not in (b'#?RADIANCE', b'#?RGBE') or
            [s for s in fields if s.startswith(b'FORMAT=')] != [b'FORMAT=32-bit_rle_rgbe']):
        raise ValueError("Choose a Radiance RGBE image")
    stop = data.find(b'\n', end+2, end+102)
    if stop < 0:
        raise ValueError("Missing HDR dimensions")
    dims = re.fullmatch(rb'-Y[ \t]+([0-9]{1,7})[ \t]+\+X[ \t]+([0-9]{1,7})', data[end+2:stop])
    if not dims:
        raise ValueError("Choose a standard -Y +X RGBE image")
    height, width = map(int, dims.groups())
    if not (0 < width <= 8192 and 0 < height <= 4096 and width*height <= 8388608):
        raise ValueError("HDR dimensions exceed limit")
    first = data[stop+1:stop+5]
    if len(first) < 4:
        raise ValueError("Missing HDR pixels")
    if width >= 8 and first[:2] == b'\x02\x02' and first[2] < 128:
        if int.from_bytes(first[2:], 'big') != width or info.st_size-stop-1 < height*12:
            raise ValueError("Invalid HDR scanline")
    elif info.st_size-stop-1 != width*height*4 or first[:3] == b'\x01\x01\x01':
        raise ValueError("Invalid flat RGBE data")
    return width, height


def _environment_ready045():
    try:
        return 'token' in bpy.ops.scene.jinzhao_environment045.get_rna_type().properties
    except (AttributeError, KeyError, RuntimeError):
        return False


def resolve_copy(token):
    from zz_ohos_modeling import projects
    webp = 'webp' in _ACTIONS and re.fullmatch(r'Import-0312_[a-zA-Z0-9_-]{6}/source\.webp', token)
    hdr = re.fullmatch(r'Import-0312_[a-zA-Z0-9_-]{6}/source\.hdr', token)
    if not hdr and not webp and not re.fullmatch(r'Import-[a-zA-Z0-9_-]+/source\.(blend|obj|stl|png|jpg|jpeg|exr)', token):
        raise ValueError("Choose a document from System Imports")
    base = Path(projects())
    path = base / token
    if (path.parent.is_symlink() or path.is_symlink() or not path.is_file()
            or path.resolve().parent.parent != base.resolve() or not path.stat().st_size):
        raise ValueError("Missing or invalid import")
    if hdr:
        _check_hdr045(path)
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
            if ext == '.hdr':
                if not _environment_ready045():
                    raise ValueError("环境设置尚未就绪")
                return bpy.ops.scene.jinzhao_environment045('EXEC_DEFAULT', token=self.token)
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
            if ext != 'hdr':
                layout.operator('ohos.use_import0310',text=label).token = token
            if ext in {'hdr', 'exr'} and _environment_ready045():
                title = f"环境 {ext.upper()}   {when}   {short}"
                layout.operator('scene.jinzhao_environment045', text=title).token = token
            elif ext == 'hdr':
                layout.label(text="环境设置尚未就绪")


# Project copies and system imports are separate sources, even with the same basename.
def _asset_bytes043(value):
    # Blender 4.5 stores the whole path, directory including its trailing separator
    # and file name in FILE_MAX, FILE_MAXDIR and FILE_MAXFILE UTF-8 buffers.
    text = str(value).replace('\\', '/')
    parent, sep, leaf = text.rpartition('/')
    lengths = tuple(len(s.encode('utf8')) for s in (text, parent+sep, leaf))
    if ('\0' in text or not leaf or lengths[0] >= 1024 or
            lengths[1] >= 768 or lengths[2] >= 256):
        raise ValueError("资产库路径过长或无效，请缩短文件名与目录")
    return lengths


def _asset_relative043(path, project):
    if not project:
        return False
    from os.path import relpath
    try:
        relative = relpath(str(path), str(Path(project).parent))
    except ValueError:
        raise ValueError("资产库与工程不在同一存储位置")
    _asset_bytes043('//' + relative)
    return True


def _asset_source043(token):
    from zz_ohos_modeling import projects, _path_for_existing, _stamp
    from os import fstat
    base = Path(projects())
    if base.is_symlink() or not base.is_dir() or base.resolve() != base:
        raise ValueError("工程文件夹已变更")
    if re.fullmatch(r'Import-[a-zA-Z0-9_-]+/source\.blend', token):
        path = resolve_copy(token)
    elif token and Path(token).name == token and not any(c in token for c in ':/\\') and not token.startswith('.'):
        path = Path(_path_for_existing(token))
    else:
        raise ValueError("请选择工程副本或已导入的资产库")
    _asset_bytes043(path)
    if path.resolve() != path or path.stat().st_nlink != 1:
        raise ValueError("不支持重定向或重复引用的资产文件")
    if bpy.data.filepath and path.samefile(bpy.data.filepath):
        raise ValueError("请从其他工程选择资产")
    with path.open('rb') as f:
        before = _stamp(fstat(f.fileno()))
        header = f.read(12)
        if len(header) != 12 or not header.startswith((b'BLENDER', b'\x1f\x8b', b'\x28\xb5\x2f\xfd')):
            raise ValueError("无法识别资产库文件")
        if before != _stamp(fstat(f.fileno())) or before != _stamp(path.lstat()):
            raise ValueError("资产文件已变化，请重新选择")
    return path, repr(before)


def _asset_catalog043(token, expected=''):
    path, stamp = _asset_source043(token)
    if expected and stamp != expected:
        raise ValueError("资产文件已变化，请重新选择")
    with bpy.data.libraries.load(str(path), assets_only=True) as (source, target):
        items = [(key, name) for key in ('objects', 'materials') for name in sorted(getattr(source, key))]
    if _asset_source043(token) != (path, stamp):
        raise ValueError("资产文件已变化，请重新选择")
    if not items:
        raise ValueError("本文件没有已标记的物体或材质资产")
    return path, stamp, items


def _active_mesh043(context):
    obj = context.active_object
    if not obj or obj.type != 'MESH' or not obj.select_get() or context.mode != 'OBJECT':
        raise ValueError("请在物体模式选中一个网格")
    space = context.space_data
    if not (obj.visible_get(viewport=space) if getattr(space, 'type', '') == 'VIEW_3D' else obj.visible_get()):
        raise ValueError("请选择可见的网格")
    return obj


def _local043(block):
    if not block or block.library or block.override_library or not block.is_editable or block.is_missing:
        raise ValueError("请选择可编辑的本地数据")
    return block


class OHOS_OT_mark_asset043(bpy.types.Operator):
    bl_idname = 'ohos.mark_asset043'
    bl_label = "标记资产"
    bl_description = "在当前工程标记资产，保存新副本后可在其他工程追加或链接"
    bl_options = {'UNDO'}
    material: bpy.props.BoolProperty(default=False, options={'SKIP_SAVE'})

    def execute(self, context):
        try:
            obj = _active_mesh043(context)
            block = _local043(obj.active_material if self.material else obj)
            if block.asset_data:
                raise ValueError("这项数据已经是资产")
            block.asset_mark()
            if not block.asset_data:
                raise ValueError("当前数据不支持资产标记")
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "已标记 " + block.name + "，请保存新副本")
        return {'FINISHED'}


def _asset_destination043(context, kind):
    if context.mode != 'OBJECT':
        raise ValueError("请切换到物体模式")
    if kind == 'materials':
        obj = _local043(_active_mesh043(context))
        mesh = _local043(obj.data)
        if mesh.users != 1:
            raise ValueError("请先将网格设为单用户")
        return mesh.materials
    if kind != 'objects':
        raise ValueError("不支持的资产类别")
    _local043(context.scene)
    return _local043(context.scene.collection).objects


def _asset_in_use043(path, name, kind):
    for block in getattr(bpy.data, kind):
        if block.name == name and block.library:
            existing = Path(bpy.path.abspath(block.library.filepath)).resolve()
            if existing == path:
                return True
    return False


def _link_state043():
    # Count actual references, not transient Library IDs retained after append.
    blocks = bpy.data.user_map()
    linked = [x for x in blocks if x.library]
    missing = [x.name for x in linked if x.is_missing or x.library.is_missing]
    libs = {x.library for x in linked}
    bad_libs = [lib.name for lib in bpy.data.libraries if lib.is_missing]
    return len(libs), len(linked), sorted(bad_libs), sorted(missing)


def _missing_project_images043(before=()):
    # Probe file metadata only. Restrict this check to ordinary, unpacked
    # image files under the project's private root, with no redirected parents.
    from zz_ohos_modeling import projects
    base = Path(projects())
    if not base.is_absolute() or base.is_symlink() or base.resolve() != base:
        return []
    absent = []
    for image in bpy.data.images:
        if (image.as_pointer() in before or not image.users or image.source != 'FILE'
                or image.packed_files or image.use_multiview or not image.filepath):
            continue
        try:
            path = Path(bpy.path.abspath(image.filepath, library=image.library))
            parts = path.relative_to(base).parts
            if not parts or '..' in parts or any(':' in part for part in parts):
                continue
            cursor = base
            for part in parts:
                cursor = cursor / part
                if cursor.is_symlink() or getattr(cursor, 'is_junction', lambda: False)():
                    break
            else:
                if not path.is_file():
                    absent.append(image.name)
        except (ValueError, OSError, RuntimeError):
            continue
    return sorted(absent)


class OHOS_OT_check_assets043(bpy.types.Operator):
    bl_idname = 'ohos.check_assets043'
    bl_label = "检查库引用"
    bl_description = "检查已加载的链接、缺失占位和工程目录内的普通外部图片，不重载文件"

    def execute(self, context):
        count, links, bad, missing = _link_state043()
        if bad or missing:
            self.report({'WARNING'}, "缺失库 %d 个，受影响数据 %d 项。%s" %
                        (len(bad), len(missing), "、".join((missing or bad)[:3])))
            return {'CANCELLED'}
        absent = _missing_project_images043()
        if absent:
            self.report({'WARNING'}, "当前工程有 %d 项外部图片缺失或不可用。%s" %
                        (len(absent), "、".join(absent[:3])))
            return {'CANCELLED'}
        self.report({'INFO'}, "引用 %d 个库、%d 项数据，未发现缺失占位或工程目录内缺失的普通图片" % (count, links))
        return {'FINISHED'}


class OHOS_OT_insert_asset043(bpy.types.Operator):
    bl_idname = 'ohos.insert_asset043'
    bl_label = "使用资产"
    bl_description = "物体加入场景根集合，材质增加到选中网格末尾的材质槽。链接需要保留源文件"
    bl_options = {'UNDO'}
    token: bpy.props.StringProperty(options={'SKIP_SAVE'})
    stamp: bpy.props.StringProperty(options={'SKIP_SAVE'})
    kind: bpy.props.StringProperty(options={'SKIP_SAVE'})
    asset: bpy.props.StringProperty(options={'SKIP_SAVE'})
    link: bpy.props.BoolProperty(default=False, options={'SKIP_SAVE'})

    def execute(self, context):
        try:
            if not self.stamp or not self.asset:
                raise ValueError("请重新浏览资产库")
            dest = _asset_destination043(context, self.kind)
            path, stamp, catalog = _asset_catalog043(self.token, self.stamp)
            if (self.kind, self.asset) not in catalog:
                raise ValueError("未找到对应资产")
            if self.link and _asset_in_use043(path, self.asset, self.kind):
                raise ValueError("本工程已引用该资产，请复用已有数据")
            relative = _asset_relative043(path, bpy.data.filepath) if self.link else False
            before = {block.as_pointer() for block in bpy.data.user_map()}
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        # Native library expansion can change Main before an error is reported.
        # In this phase retain the operator's undo step and never purge unrelated IDs.
        try:
            with bpy.data.libraries.load(str(path), link=self.link, relative=relative,
                                         assets_only=True) as (src, dst):
                if self.asset not in getattr(src, self.kind):
                    raise ValueError("源资产已变化")
                setattr(dst, self.kind, [self.asset])
            item = getattr(dst, self.kind)[0]
            if not item or item.is_missing or bool(item.library) != self.link:
                raise ValueError("资产未按所选方式载入")
            if self.link and (item.library.is_missing or Path(bpy.path.abspath(item.library.filepath)).resolve() != path):
                raise ValueError("库路径不匹配")
            if _asset_source043(self.token) != (path, stamp):
                raise ValueError("读取期间资产库发生变化")
            missing = [block.name for block in bpy.data.user_map()
                       if block.is_missing and block.as_pointer() not in before]
            if missing:
                raise ValueError("缺失依赖 " + "、".join(missing[:3]))
            absent = _missing_project_images043(before)
            if self.kind == 'objects':
                dest.link(item)
            else:
                dest.append(item)
        except Exception as exc:
            if before == {block.as_pointer() for block in bpy.data.user_map()}:
                self.report({'WARNING'}, "资产未载入 " + str(exc))
                return {'CANCELLED'}
            self.report({'WARNING'}, "载入未完成，请撤销本次操作并检查源库 " + str(exc))
            return {'FINISHED'}
        status = ("已链接 " + item.name + "，请保留库副本，单独导出工程不会携带库文件"
                  if self.link else "已追加 " + item.name + "，请检查外部纹理与依赖")
        if absent:
            self.report({'WARNING'}, status + "。外部图片缺失或不可用 " + "、".join(absent[:3]))
        else:
            self.report({'INFO'}, status)
        return {'FINISHED'}


def _asset_page043(layout, token, stamp, items, start):
    layout.operator_context = 'EXEC_DEFAULT'
    layout.label(text="物体加入场景，材质加到选中网格的新槽")
    layout.label(text="链接依赖库副本，建议优先追加")
    for key, name in items[start:start+12]:
        row = layout.row(align=True)
        row.label(text=name, translate=False, icon='OBJECT_DATA' if key == 'objects' else 'MATERIAL')
        for linked, action in ((False, "追加"), (True, "链接")):
            op = row.operator('ohos.insert_asset043', text=action)
            op.token, op.stamp, op.kind, op.asset, op.link = token, stamp, key, name, linked
    for offset, title in ((start-12, "上一页"), (start+12, "下一页")):
        if 0 <= offset < len(items):
            op = layout.operator('ohos.list_assets043', text=title)
            op.token, op.stamp, op.start = token, stamp, offset


class OHOS_OT_list_assets043(bpy.types.Operator):
    bl_idname = 'ohos.list_assets043'
    bl_label = "浏览物体与材质资产"
    bl_description = "仅列出当前副本中标记的物体和材质，不切换工程"
    token: bpy.props.StringProperty(options={'SKIP_SAVE'})
    stamp: bpy.props.StringProperty(options={'SKIP_SAVE'})
    start: bpy.props.IntProperty(default=0, min=0, options={'SKIP_SAVE'})

    def execute(self, context):
        try:
            token, start = self.token, self.start
            path, stamp, items = _asset_catalog043(token, self.stamp)
            if start >= len(items):
                raise ValueError("请重新选择资产库")
            def draw(menu, ctx):
                _asset_page043(menu.layout, token, stamp, items, start)
            context.window_manager.popup_menu(draw, title="资产库  %d / %d" % (start//12+1, (len(items)+11)//12))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}


# SPDX-License-Identifier: GPL-3.0-or-later
# Insert into zz_ohos_imports0310.py alongside _asset_catalog043.
def _private_blend043(path):
    from zz_ohos_modeling import projects
    base = Path(projects())
    _asset_bytes043(path)
    if not path.is_absolute() or not path.is_relative_to(base):
        raise ValueError("仅支持应用内的工程副本和已导入的库")
    token = path.relative_to(base).as_posix()
    if not (re.fullmatch(r'Import-[a-zA-Z0-9_-]+/source\.blend', token) or
            (path.parent == base and not token.startswith('.') and
             path.suffix.lower() == '.blend' and not any(c in token for c in ':/\\'))):
        raise ValueError("库引用路径不属于应用内工程")
    if (base.is_symlink() or base.resolve() != base or not base.is_dir() or
            path.parent.is_symlink() or path.is_symlink() or path.resolve() != path):
        raise ValueError("不支持重定向的库路径")
    return token


def _relocate_state043(library):
    # Read Main into plain values. Never carry an RNA ID across lib_relocate.
    import os
    from zz_ohos_modeling import _stamp
    if bpy.context.mode != 'OBJECT' or not bpy.data.filepath:
        raise ValueError("请先保存工程副本，再切换至物体模式")
    project = Path(bpy.data.filepath)
    _private_blend043(project)
    if not project.is_file() or project.stat().st_nlink != 1:
        raise ValueError("当前工程文件已变化，请先保存副本")
    if len(bpy.data.libraries) != 1:
        raise ValueError("目前仅支持单一库引用，请检查多库或重复引用")
    lib = bpy.data.libraries[0]
    if not library or lib.name != library or lib.parent or lib.is_library_indirect or lib.packed_file:
        raise ValueError("请选择唯一的直接引用库，暂不支持间接或打包库")
    raw = lib.filepath
    if not raw or not (raw.startswith('//') or Path(raw).is_absolute()):
        raise ValueError("原库路径无效")
    source = Path(os.path.abspath(bpy.path.abspath(raw)))
    old = _private_blend043(source)
    normal = ('//' + os.path.relpath(source, project.parent) if raw.startswith('//') else str(source))
    if raw.replace('\\', '/') != normal.replace('\\', '/'):
        raise ValueError("原库路径有歧义，请检查目录")
    try:
        source.lstat()
    except FileNotFoundError:
        previous = ''
    else:
        resolved, previous = _asset_source043(old)
        if resolved != source:
            raise ValueError("原库路径已变化")

    users = bpy.data.user_map()
    linked = [block for block in users if block.library]
    if any(block.override_library for block in users):
        raise ValueError("暂不支持含库覆盖的工程")
    kinds = {'OBJECT': 'objects', 'MATERIAL': 'materials', 'MESH': 'meshes'}
    known = set()
    roots, owners, ids = [], [], []
    missing = lib.is_missing or not previous
    for block in linked:
        if block.library != lib or block.id_type not in kinds or not block.name:
            raise ValueError("暂不支持此类库依赖，请检查引用")
        key = (kinds[block.id_type], block.name)
        if key in known:
            raise ValueError("存在同名数据，请先消除歧义 " + block.name)
        known.add(key)
        ids.append((key, block.session_uid, block.is_missing, block.is_library_indirect))
        missing |= block.is_missing
        if block.is_library_indirect:
            if block.id_type not in {'MESH', 'MATERIAL'} or not users[block] or any(
                    u.library != lib or u.id_type not in {'OBJECT', 'MESH'} for u in users[block]):
                raise ValueError("不支持间接引用或混用网格与材质 " + block.name)
            continue
        if block.id_type not in {'OBJECT', 'MATERIAL'} or (not block.is_missing and not block.asset_data):
            raise ValueError("仅可重新定位已标记的物体或材质资产 " + block.name)
        local_users = tuple(sorted((u.id_type, u.name, u.session_uid)
                                   for u in users[block] if u.library is None))
        if not local_users:
            raise ValueError("缺少可核对的本地引用 " + block.name)
        roots.append(key)
        owners.append((key, local_users))
    if not roots:
        raise ValueError("没有可更新的物体或材质引用")
    # Local appends may legitimately share names. Check that these users survive.
    root_keys = set(roots)
    local = tuple(sorted((x.id_type, x.name, x.session_uid,
                          tuple(sorted(u.session_uid for u in us if not u.library)))
                         for x, us in users.items() if not x.library and
                         (kinds.get(x.id_type), x.name) in root_keys))
    owners = tuple(sorted(owners))
    state = (str(project), _stamp(project.lstat()), lib.session_uid, raw, previous,
             tuple(sorted(ids)), owners, local)
    return dict(library=lib.name, source=str(source), missing=bool(missing),
                items=tuple(sorted(roots)), known=tuple(sorted(known)), owners=owners,
                state=state, local=local, relative=raw.startswith('//'))


def _prepare_relocate043(library, token, expected=''):
    # Every rejection here is before dispatch. No linked data is imported.
    try:
        plan = _relocate_state043(library)
        target, stamp = _asset_source043(token)
        if expected and expected != stamp:
            raise ValueError("目标库已变化，请重新选择")
        if _private_blend043(target) != token or Path(plan['source']) == target:
            raise ValueError("请选择与原库不同的应用内文件")
        relative = _asset_relative043(target, bpy.data.filepath)
        _, _, marked = _asset_catalog043(token, stamp)
        for key in plan['items']:
            if marked.count(key) != 1:
                raise ValueError("目标库缺少同类型的唯一已标记资产 " + key[1])
        # A missing library can expose only its direct placeholder IDs.
        with bpy.data.libraries.load(str(target)) as (available, unused):
            for group, name in plan['known']:
                if getattr(available, group).count(name) != 1:
                    raise ValueError("目标库缺少同类型的唯一依赖 " + name)
        if _asset_source043(token) != (target, stamp) or _relocate_state043(library) != plan:
            raise ValueError("库或工程引用已变化，请重新选择")
        if not bpy.ops.wm.lib_relocate.poll():
            raise ValueError("当前环境无法重新定位库")
        plan.update(token=token, stamp=stamp, target=str(target), relative=relative)
        return plan
    except Exception as exc:
        raise ValueError(str(exc) or "无法核对库文件") from exc


def _relocate043(library, token, expected):
    import os
    if not expected:
        raise ValueError("请先确认目标库")
    plan = _prepare_relocate043(library, token, expected)
    target = Path(plan['target'])
    try:
        result = bpy.ops.wm.lib_relocate(
            'EXEC_DEFAULT', library=library, filepath=str(target), filename=target.name,
            directory=str(target.parent) + os.sep, files=[dict(name=target.name)],
            relative_path=plan['relative'])
        if result != {'FINISHED'} or len(bpy.data.libraries) != 1:
            raise RuntimeError("未完成全部库引用的更新")
        after = _relocate_state043(bpy.data.libraries[0].name)
        if (after['missing'] or Path(after['source']) != target or
                after['relative'] != plan['relative'] or after['items'] != plan['items'] or
                after['owners'] != plan['owners'] or after['local'] != plan['local'] or
                not set(plan['known']).issubset(after['known']) or
                _asset_source043(token) != (target, plan['stamp'])):
            raise RuntimeError("新库路径、文件或数据引用未通过复核")
        after.update(token=token, target=str(target), stamp=plan['stamp'])
        return after
    except Exception as exc:
        # Even a failed native operation may have changed Main. Preserve undo.
        raise RuntimeError(str(exc) or "库更新未通过复核") from exc


# No preference writes. Show only private project copies and completed system imports.
def _sources043():
    from zz_ohos_modeling import projects, project_files, _stamp
    base = Path(projects())
    if not base.is_dir() or base.is_symlink() or base.resolve() != base:
        return []
    rows = []
    # Scanning the asset menu must never decode or validate unrelated texture imports.
    for folder in base.glob('Import-*'):
        if not re.fullmatch('Import-[a-zA-Z0-9_-]+', folder.name):
            continue
        try:
            if folder.is_symlink() or folder.resolve() != folder or not folder.is_dir():
                continue
            file = folder / 'source.blend'
            if file.is_symlink() or not file.is_file() or file.resolve() != file:
                continue
            info = file.lstat()
            when = time.strftime('%m-%d %H:%M', time.localtime(info.st_mtime))
            rows.append((info.st_mtime_ns, "导入  " + when + "  " + folder.name[7:],
                         folder.name + '/source.blend', repr(_stamp(info))))
        except (OSError, ValueError, OverflowError, RuntimeError):
            continue
    result = [(label, token, stamp) for _, label, token, stamp in sorted(rows, reverse=True)]
    for name in project_files():
        try:
            file = base / name
            if not name.startswith('.') and not file.is_symlink() and file.is_file():
                result.append((name, name, repr(_stamp(file.lstat()))))
        except OSError:
            continue
    return result


def _source_buttons043(layout, operation, reference=''):
    try:
        rows = _sources043()
    except (OSError, RuntimeError, ValueError):
        layout.label(text="工程文件夹暂不可读")
        return
    if not rows:
        layout.label(text="请先保存副本或导入 .blend 文件")
    for label, token, stamp in rows:
        button = layout.operator(operation, text=label, translate=False)
        button.token, button.stamp = token, stamp
        if reference:
            button.reference = reference


def _lib_key043(lib):
    return repr((bpy.data.filepath, lib.session_uid, lib.name, lib.filepath))


def _live_library043(reference):
    names = [lib.name for lib in bpy.data.libraries if _lib_key043(lib) == reference]
    if len(names) != 1:
        raise ValueError("工程或库引用已变化，请重新选择")
    return names[0]


def _plan_key043(plan):
    import hashlib
    data = (plan['library'], plan['token'], plan['stamp'], tuple(sorted(plan['items'])),
            plan['missing'], plan['source'], plan['target'], plan['relative'], plan.get('state', ()))
    return hashlib.sha256(repr(data).encode()).hexdigest()


def _dialog_plan043(context, reference, token, stamp):
    from zz_ohos_paint_save0313 import check_clean
    if context.mode != 'OBJECT' or not stamp:
        raise ValueError("请切换至物体模式并重新选择库文件")
    check_clean()
    return _prepare_relocate043(_live_library043(reference), token, stamp)


class OHOS_OT_move_library043(bpy.types.Operator):
    bl_idname = 'ohos.move_library043'
    bl_label = "重新定位资产库"
    bl_description = "检查新库包含的物体与材质，确认后更新当前工程的库引用。不会移动源文件"
    bl_options = {'UNDO'}
    reference: bpy.props.StringProperty(options={'SKIP_SAVE', 'HIDDEN'})
    token: bpy.props.StringProperty(options={'SKIP_SAVE', 'HIDDEN'})
    stamp: bpy.props.StringProperty(options={'SKIP_SAVE', 'HIDDEN'})
    confirmation: bpy.props.StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    def invoke(self, context, event):
        try:
            plan = _dialog_plan043(context, self.reference, self.token, self.stamp)
            self.confirmation = _plan_key043(plan)
            self._summary = (plan['library'], plan['relative'], tuple(plan['items']))
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(
            self, width=470, title="确认重新定位资产库", confirm_text="更新引用")

    def draw(self, context):
        layout = self.layout
        original, relative, items = self._summary
        layout.label(text="原库  " + original, translate=False)
        layout.label(text="新库  " + self.token, translate=False)
        layout.label(text="相对路径" if relative else "绝对路径")
        layout.separator()
        layout.label(text="将更新 %d 项引用" % len(items))
        for group, name in items[:6]:
            layout.label(text=("物体  " if group == "objects" else "材质  ") + name, translate=False)
        if len(items) > 6:
            layout.label(text="以及其他 %d 项" % (len(items)-6))
        layout.separator()
        layout.label(text="同名资产的内容可能不同，请确认来源。")
        layout.label(text="保留原工程，检查外部纹理后另存新副本。")

    def execute(self, context):
        try:
            if not self.confirmation:
                raise ValueError("请先确认要更新的库与资产")
            plan = _dialog_plan043(context, self.reference, self.token, self.stamp)
            if _plan_key043(plan) != self.confirmation:
                raise ValueError("库引用已变化，请重新核对")
            name = plan['library']
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        try:
            _relocate043(name, self.token, self.stamp)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        except Exception as exc:
            # The native operator may already have edited Main. Keep an undo step.
            self.report({'WARNING'}, "库更新未通过复核，请撤销并检查引用 " + str(exc))
            return {'FINISHED'}
        self.report({'INFO'}, "已重新定位 %d 项引用，请检查纹理并另存副本" % len(plan['items']))
        return {'FINISHED'}


class OHOS_OT_choose_library043(bpy.types.Operator):
    bl_idname = 'ohos.choose_library043'
    bl_label = "选择替代库"
    bl_description = "从应用内的工程副本或已导入文件选择新库"
    reference: bpy.props.StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    def execute(self, context):
        reference = self.reference
        try:
            name = _live_library043(reference)
            def draw(menu, ctx):
                menu.layout.operator_context = 'INVOKE_DEFAULT'
                _source_buttons043(menu.layout, 'ohos.move_library043', reference)
            context.window_manager.popup_menu(draw, title="为 %s 选择新库" % name)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}


class OHOS_MT_relink043(bpy.types.Menu):
    bl_idname = 'OHOS_MT_relink043'
    bl_label = "重新定位资产库"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = 'EXEC_DEFAULT'
        linked = {block.library for block in bpy.data.user_map() if block.library}
        count = 0
        for lib in bpy.data.libraries:
            if lib not in linked or lib.parent or lib.is_library_indirect:
                continue
            title = ("缺失  " if lib.is_missing else "") + lib.name + "   " + lib.filepath
            layout.operator('ohos.choose_library043', text=title, translate=False).reference = _lib_key043(lib)
            count += 1
        if not count:
            layout.label(text="没有可重新定位的直接引用库")


class OHOS_MT_assets043(bpy.types.Menu):
    bl_idname = 'OHOS_MT_assets043'
    bl_label = "今朝3D · 资产库"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = 'EXEC_DEFAULT'
        if getattr(context.area, 'type', '') == 'VIEW_3D':
            switch = layout.operator('wm.context_set_enum', text="将当前视图切换为资产浏览器")
            switch.data_path, switch.value = 'area.ui_type', 'ASSETS'
            layout.separator()
        layout.operator('ohos.mark_asset043', text="标记选中网格为资产").material = False
        layout.operator('ohos.mark_asset043', text="标记活动材质为资产").material = True
        layout.operator('ohos.snapshot', text="保存新副本")
        layout.operator('ohos.check_assets043')
        if bpy.data.libraries:
            layout.menu('OHOS_MT_relink043')
        layout.separator()
        layout.label(text="用 Ctrl Alt Shift I 导入资产库文件")
        _source_buttons043(layout, 'ohos.list_assets043')


_asset_classes043 = (OHOS_OT_mark_asset043, OHOS_OT_check_assets043,
                     OHOS_OT_insert_asset043, OHOS_OT_list_assets043,
                     OHOS_OT_move_library043, OHOS_OT_choose_library043,
                     OHOS_MT_relink043, OHOS_MT_assets043)


def menu(self,context):
    self.layout.menu('OHOS_MT_assets043')
    self.layout.menu('OHOS_MT_imports0310',icon='FILE_FOLDER')


def register():
    bpy.utils.register_class(OHOS_OT_use_import0310)
    bpy.utils.register_class(OHOS_MT_imports0310)
    for cls in _asset_classes043:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file.append(menu)


def unregister():
    bpy.types.TOPBAR_MT_file.remove(menu)
    for cls in reversed(_asset_classes043):
        bpy.utils.unregister_class(cls)
    bpy.utils.unregister_class(OHOS_MT_imports0310)
    bpy.utils.unregister_class(OHOS_OT_use_import0310)
