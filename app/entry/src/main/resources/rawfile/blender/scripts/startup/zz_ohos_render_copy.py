# SPDX-License-Identifier: GPL-3.0-or-later
"""Save the selected Render Result slot in a fresh PNG or single-layer OpenEXR file."""
import os
from pathlib import Path
import tempfile
import time

import bpy


def check_png(path, file_fields=None):
    # Do not publish a truncated render when the encoder or storage runs out of space.
    from binascii import crc32
    with path.open('rb') as f:
        if f.read(8) != b'\x89PNG\r\n\x1a\n':
            raise ValueError('Expected a PNG render')
        size = None
        payload = 0
        while True:
            header = f.read(8)
            if len(header) != 8:
                raise ValueError('PNG is incomplete')
            remaining = int.from_bytes(header[:4],'big')
            kind = header[4:]
            if file_fields is not None and kind in (b'tEXt', b'zTXt', b'iTXt') and remaining >= 5:
                start = f.tell()
                if f.read(5).lower() == b'file\0':
                    # Drop the entire text chunk including length, type and CRC.
                    file_fields.append((start - 8, remaining + 12))
                f.seek(start)
            crc = crc32(kind)
            if size is None:
                if kind != b'IHDR' or remaining != 13:
                    raise ValueError('Missing PNG header')
                data = f.read(13)
                size = (int.from_bytes(data[:4],'big'),int.from_bytes(data[4:8],'big'))
                if len(data)!=13 or min(size)<1:
                    raise ValueError('Invalid PNG dimensions')
                crc = crc32(data,crc)
                remaining = 0
            elif kind == b'IHDR':
                raise ValueError('Multiple PNG headers')
            if kind == b'IDAT':
                payload += remaining
            if kind == b'IEND' and (remaining or not payload):
                raise ValueError('Missing PNG data or invalid end')
            while remaining:
                data = f.read(min(remaining,262144))
                if not data:
                    raise ValueError('PNG data is incomplete')
                remaining -= len(data)
                crc = crc32(data,crc)
            if f.read(4) != crc.to_bytes(4,'big'):
                raise ValueError('Damaged PNG chunk')
            if kind == b'IEND':
                if f.read(1):
                    raise ValueError('Unexpected PNG trailer')
                return size


_LOSSLESS = {'NONE': (0, 1), 'RLE': (1, 1), 'ZIPS': (2, 1), 'ZIP': (3, 16), 'PIZ': (4, 32)}


def check_exr(path, settings, file_fields=None):
    """Check Blender's own scanline output for incomplete headers, offset tables or writes."""
    import struct
    codec, rows = _LOSSLESS[settings.exr_codec]
    mode = settings.color_mode
    bits = int(settings.color_depth)
    with path.open('rb') as stream:
        end = os.fstat(stream.fileno()).st_size

        def read(count):
            data = stream.read(count)
            if len(data)!=count:
                raise ValueError('Incomplete OpenEXR render')
            return data

        def check_zip(count, raw):
            # Bound input and inflated output independently, including the final short row group.
            import zlib
            decoder = zlib.decompressobj()
            left = raw
            try:
                while count:
                    data = read(min(count, 65536))
                    count -= len(data)
                    while data:
                        available = len(data)
                        produced = len(decoder.decompress(data, min(65536, left + 1)))
                        left -= produced
                        data = decoder.unconsumed_tail
                        if left < 0 or decoder.unused_data or (decoder.eof and (data or count)):
                            raise ValueError('Unexpected OpenEXR ZIP payload')
                        if not produced and len(data) == available:
                            raise ValueError('Invalid OpenEXR ZIP stream')
            except zlib.error as exc:
                raise ValueError('Damaged OpenEXR ZIP data') from exc
            if left or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                raise ValueError('Incomplete OpenEXR ZIP data')

        def name():
            value = bytearray()
            for _ in range(256):
                byte = read(1)
                if byte == b'\0':
                    return bytes(value)
                value += byte
            raise ValueError('Oversized OpenEXR attribute name')

        magic, version = struct.unpack('<II',read(8))
        if magic!=20000630 or version not in (2,0x402):
            raise ValueError('Expected a single-part scanline OpenEXR file')
        expected = {b'channels':b'chlist', b'dataWindow':b'box2i', b'displayWindow':b'box2i',
                    b'lineOrder':b'lineOrder', b'compression':b'compression'}
        header = {}
        while key := name():
            attr_type = name()
            length, = struct.unpack('<I',read(4))
            if length>end-stream.tell():
                raise ValueError('Incomplete OpenEXR attribute')
            if file_fields is not None and key.lower() == b'file':
                if attr_type != b'string':
                    raise ValueError('Unexpected OpenEXR File metadata type')
                if length:
                    file_fields.append((stream.tell(), length))
            if key not in expected:
                stream.seek(length,os.SEEK_CUR)
                continue
            if attr_type!=expected[key] or key in header or length>4096:
                raise ValueError('Invalid OpenEXR header')
            header[key] = read(length)
        if (header.keys()!=expected.keys() or len(header[b'dataWindow'])!=16 or len(header[b'displayWindow'])!=16
                or header[b'lineOrder'] not in (b'\x00',b'\x01') or header[b'compression']!=bytes([codec])):
            raise ValueError('Unexpected OpenEXR header or compression')
        # OpenEXR Header::sanityCheck. The display aperture need not match the stored crop.
        def window(key):
            x0, y0, x1, y1 = struct.unpack('<4i', header[key])
            limit = 0x3fffffff
            if not (-limit < x0 <= x1 < limit and -limit < y0 <= y1 < limit):
                raise ValueError('Invalid OpenEXR ' + key.decode('ascii'))
            return x0, y0, x1, y1

        window(b'displayWindow')
        x,y,xmax,ymax = window(b'dataWindow')
        w,h = xmax-x+1,ymax-y+1
        if not 0<w<=65536 or not 0<h<=65536:
            raise ValueError('Invalid OpenEXR dimensions')
        channels = header[b'channels']
        labels = set()
        while channels!=b'\0':
            label, sep, data = channels.partition(b'\0')
            if not sep or not label or len(data)<16 or label in labels:
                raise ValueError('Damaged OpenEXR channel list')
            dtype,xstep,ystep = struct.unpack('<i4xii',data[:16])
            if (dtype,xstep,ystep)!=(bits//16,1,1):
                raise ValueError('Unexpected channel precision or subsampling')
            labels.add(label)
            channels = data[16:]
        if labels!={ch.encode() for ch in mode}:
            raise ValueError('Unexpected OpenEXR channels')
        count = (h+rows-1)//rows
        offsets = struct.unpack('<'+str(count)+'Q',read(count*8))
        remaining = set(range(count))
        # The table is indexed by scanline, while encoders may write blocks out of order.
        while remaining:
            position = stream.tell()
            first,n = struct.unpack('<iI',read(8))
            index, rem = divmod(first-y,rows)
            if rem or index not in remaining or offsets[index]!=position:
                raise ValueError('Missing or invalid OpenEXR scanline block')
            raw = w*min(rows,ymax-first+1)*len(labels)*(bits//8)
            if n<1 or n>end-stream.tell() or n>raw or (codec==0 and n!=raw):
                raise ValueError('Incomplete OpenEXR pixel data')
            # OpenEXR stores the original row bytes when ZIP would not shrink them.
            if codec in (2, 3) and n < raw:
                check_zip(n, raw)
            else:
                stream.seek(n,os.SEEK_CUR)
            remaining.remove(index)
        if stream.tell()!=end:
            raise ValueError('Unexpected OpenEXR trailer')
        return w,h


def _omit_file_paths(source, fields, exr):
    """Filter only the automatic File metadata in a new staged render, never in an existing file."""
    from shutil import copyfileobj
    result = source.with_name('filtered' + source.suffix)
    with source.open('rb') as reader, result.open('xb') as writer:
        for start, length in fields:
            if start < reader.tell() or length < 1:
                raise ValueError('Invalid render metadata range')
            while reader.tell() < start:
                part = reader.read(min(262144, start - reader.tell()))
                if not part:
                    raise ValueError('Incomplete render metadata')
                writer.write(part)
            reader.seek(length, os.SEEK_CUR)
            # Preserve EXR attribute lengths, scanline offsets and payload bytes exactly.
            if exr is not None:
                while length:
                    n = min(length, 262144)
                    writer.write(b' ' * n)
                    length -= n
        copyfileobj(reader, writer, length=262144)
    return result


def write_copy(root, writer, exr=None, *, omit_path=False, canvas=False):
    if canvas and exr is not None:
        raise ValueError('Canvas copy requires a PNG')
    root = Path(root)
    root.mkdir(exist_ok=True, parents=True)
    if not root.is_dir() or root.is_symlink():
        raise ValueError('Invalid project folder')
    with tempfile.TemporaryDirectory(dir=root, prefix='.render-') as stage:
        suffix = '.exr' if exr is not None else '.png'
        temp = Path(stage)/('image'+suffix)
        writer(str(temp))
        if temp.is_symlink() or not temp.is_file():
            raise ValueError('Render Result produced no file')
        fields = [] if omit_path else None
        size = check_exr(temp, exr, fields) if exr is not None else check_png(temp, fields)
        if fields:
            temp = _omit_file_paths(temp, fields, exr)
            checked = check_exr(temp, exr) if exr is not None else check_png(temp)
            if checked != size:
                raise ValueError('Render dimensions changed')
        # Reserve a fresh name. The picker ignores empty files and staging directories.
        fd,name = tempfile.mkstemp(dir=root,prefix=time.strftime(('Canvas_' if canvas else 'Render_')+'%Y%m%d_%H%M%S_'),suffix=suffix)
        target = Path(name)
        try:
            reserved = os.fstat(fd)
        finally:
            os.close(fd)
        def own_reservation():
            try:
                current = target.lstat()
                return current.st_size==0 and os.path.samestat(current,reserved)
            except OSError:
                return False
        if not own_reservation():
            raise OSError('The reserved render name changed')
        published = False
        try:
            os.replace(temp,target)
            published = True
        finally:
            if not published and own_reservation():
                target.unlink()
    return target,size


def save(scene, *, omit_path=False):
    from zz_ohos_modeling import projects
    if bpy.app.is_job_running('RENDER'):
        raise ValueError('Wait until the render finishes')
    settings = scene.render.image_settings
    if (scene.render.use_multiview or getattr(settings,'media_type','IMAGE')!='IMAGE'
            or settings.file_format not in {'PNG','OPEN_EXR'}):
        raise ValueError('Choose single-view PNG or single-layer OpenEXR in Output Properties')
    exr = settings if settings.file_format=='OPEN_EXR' else None
    if exr is not None:
        if not getattr(bpy.app.build_options,'image_openexr',False) or not hasattr(exr,'exr_codec'):
            raise ValueError('This 今朝3D build does not support OpenEXR output')
        if exr.color_depth not in {'16','32'} or exr.color_mode not in {'RGB','RGBA'}:
            raise ValueError('Choose RGB or RGBA with half or full float channels')
        if exr.exr_codec not in _LOSSLESS:
            raise ValueError('Choose ZIP, ZIPS, PIZ, RLE or uncompressed OpenEXR')
    results = [im for im in bpy.data.images if im.type=='RENDER_RESULT' and im.source=='VIEWER']
    if len(results)!=1:
        raise ValueError('Render an image first')
    image, = results
    return write_copy(projects(),lambda path:image.save_render(path,scene=scene),exr, omit_path=omit_path)


def _execute(operator, context, omit_path):
    try:
        file,(w,h) = save(context.scene, omit_path=omit_path)
    except (OSError,RuntimeError,ValueError) as exc:
        operator.report({'WARNING'},str(exc))
        return {'CANCELLED'}
    operator.report({'INFO'},f'Saved {file.name} ({w} x {h}). Export with Ctrl Alt Shift S')
    return {'FINISHED'}


class OHOS_OT_render_copy(bpy.types.Operator):
    bl_idname = 'ohos.render_copy'
    bl_label = 'Save Render Copy'
    bl_description = 'Save the current Render Result in the project folder for export with Ctrl Alt Shift S'

    def execute(self, context):
        return _execute(self, context, False)


class OHOS_OT_render_copy_omit_path(bpy.types.Operator):
    bl_idname = 'ohos.render_copy_omit_path'
    bl_label = 'Save Render Copy Without File Path Metadata'
    bl_description = ('Omit the automatic File path only. Visible stamps, notes and other metadata remain. '
                      'Export with Ctrl Alt Shift S')

    def execute(self, context):
        return _execute(self, context, True)


# SPDX-License-Identifier: GPL-3.0-or-later
# Three new area lights. Do not select, parent, modify or rename input objects.
def _light_bounds045(context):
    from math import isfinite
    from mathutils import Vector
    if context.mode != 'OBJECT' or bpy.app.is_job_running('RENDER'):
        raise ValueError("请在物体模式下操作，渲染期间请稍候")
    scene = context.scene
    if scene.library or scene.override_library or not scene.is_editable:
        raise ValueError("需要可编辑的本地场景")
    layer = context.view_layer
    meshes = {obj for obj in layer.objects.selected if obj.type == 'MESH'}
    visible = {obj for obj in context.selected_objects if obj.type == 'MESH'}
    if not meshes or visible != meshes:
        raise ValueError("请选择可见网格，并检查隐藏的旧选区")
    space = context.space_data
    if getattr(space, 'type', '') != 'VIEW_3D':
        space = None
        if context.screen and any(a.type == 'VIEW_3D' and a.spaces.active.local_view
                                  for a in context.screen.areas):
            raise ValueError("局部视图中请使用该视图内的布光入口")
    graph = context.evaluated_depsgraph_get()
    lo, hi = [float('inf')] * 3, [float('-inf')] * 3
    for obj in meshes:
        shown = (obj.visible_get(view_layer=layer, viewport=space) if space else
                 obj.visible_get(view_layer=layer))
        if not shown or obj.is_missing or not obj.data or obj.data.is_missing:
            raise ValueError("选中网格不可见或数据缺失")
        item = obj.evaluated_get(graph)
        if not item.data or not item.data.vertices:
            raise ValueError("有选中网格求值后为空")
        for corner in item.bound_box:
            for i, value in enumerate(item.matrix_world @ Vector(corner)):
                if not isfinite(value):
                    raise ValueError("请检查物体变换与边界")
                lo[i], hi[i] = min(lo[i], value), max(hi[i], value)
    center = (Vector(lo) + Vector(hi)) * 0.5
    radius = (Vector(hi) - Vector(lo)).length * 0.5
    if not isfinite(radius) or radius <= 0 or not all(isfinite(x) for x in center):
        raise ValueError("选中网格需要有效的空间范围")
    return center, radius, space, len(meshes)


def _place_light045(obj, center, radius, bearing, tilt, size, color, power):
    from math import cos, sin
    from mathutils import Vector
    direction = Vector((cos(bearing)*cos(tilt), sin(bearing)*cos(tilt), sin(tilt)))
    obj.location = center + direction * (radius*2.8)
    aim = center - obj.location
    if not aim.length or not all(abs(x) < float('inf') for x in aim):
        raise ValueError("请检查网格尺寸或离原点的距离")
    obj.rotation_euler = aim.to_track_quat('-Z', 'Y').to_euler()
    lamp = obj.data
    lamp.shape = 'DISK'
    lamp.color = color
    lamp.size = size * radius
    lamp.energy = power * radius * radius
    if (abs(lamp.energy - power*radius*radius) > power*radius*radius*1e-5 or
            abs(lamp.size - size*radius) > size*radius*1e-5):
        raise ValueError("所选范围超出灯光参数限制")


class _LightUndo045(RuntimeError):
    pass


def _three_point045(context, strength, angle, softness):
    from math import atan2, isfinite, pi, radians
    if not all(isfinite(v) for v in (strength, angle, softness)) or min(strength, softness) <= 0:
        raise ValueError("请检查灯光参数")
    center, radius, space, count = _light_bounds045(context)
    scene = context.scene
    front = -pi/2
    if scene.camera:
        eye = scene.camera.evaluated_get(context.evaluated_depsgraph_get()).matrix_world.translation - center
        if abs(eye.x) + abs(eye.y) > radius*1e-6:
            front = atan2(eye.y, eye.x)
    specs = (("主光", -42, 43, 1.28, (1.0, 0.86, 0.71), 80),
             ("补光", 58, 24, 1.85, (0.65, 0.80, 1.0), 28),
             ("轮廓光", 145, 38, 0.95, (0.88, 0.94, 1.0), 92))
    group = None
    objects, lamps = [], []
    try:
        group = bpy.data.collections.new("今朝3D · 三点布光")
        for title, yaw, tilt, size, color, power in specs:
            lamp = bpy.data.lights.new(title, type='AREA')
            lamps.append(lamp)
            obj = bpy.data.objects.new(title, lamp)
            objects.append(obj)
            _place_light045(obj, center, radius, front + angle + radians(yaw),
                            radians(tilt), size*softness, color, power*strength)
            group.objects.link(obj)
        scene.collection.children.link(group)
        if space and space.local_view:
            context.view_layer.update()
            for obj in objects:
                obj.local_view_set(space, True)
                if not obj.local_view_get(space):
                    raise ValueError("无法在局部视图加入灯光")
        return group.name, count
    except Exception:
        try:
            if group:
                bpy.data.collections.remove(group)
            for obj in reversed(objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            for lamp in reversed(lamps):
                bpy.data.lights.remove(lamp)
        except Exception as exc:
            raise _LightUndo045("无法完整移除新建灯光，请撤销并核对场景") from exc
        raise


class SCENE_OT_jinzhao_three_point045(bpy.types.Operator):
    bl_idname = 'scene.jinzhao_three_point045'
    bl_label = "今朝3D · 三点布光"
    bl_description = "根据选中网格的范围新增一组主光、补光与轮廓光，保留已有灯光和环境。每次运行均新建集合"
    bl_options = {'REGISTER', 'UNDO'}
    strength: bpy.props.FloatProperty(name="亮度倍率", default=1, min=0.001, soft_max=5,
                                      options={'SKIP_SAVE'})
    angle: bpy.props.FloatProperty(name="水平旋转", subtype='ANGLE', default=0,
                                   soft_min=-3.141593, soft_max=3.141593, options={'SKIP_SAVE'})
    softness: bpy.props.FloatProperty(name="光源大小倍率", default=1, min=0.01, soft_max=3,
                                      options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and not bpy.app.is_job_running('RENDER')

    def execute(self, context):
        try:
            group, count = _three_point045(context, self.strength, self.angle, self.softness)
        except _LightUndo045 as exc:
            self.report({'WARNING'}, str(exc))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "已为 %d 个网格添加灯光，集合为 %s" % (count, group))
        return {'FINISHED'}


# SPDX-License-Identifier: GPL-3.0-or-later
# Insert alongside zz_ohos_render_copy.py. The standalone module exposes
# _env045_register(), _env045_unregister() and _env045_menu(self, context).
import bpy

_ENV045_MARK = "_jinzhao_environment_045"
_ENV045_OLD = "_jinzhao_environment_previous_045"
_ENV045_LIMIT = 136 * 1024 * 1024


def _env045_source(filepath):
    import os
    from pathlib import Path
    import stat

    if not filepath or "\0" in filepath or "://" in filepath or filepath.startswith("\\\\"):
        raise ValueError("请选择本地 HDR 或 EXR 文件")
    if filepath.startswith("//") and not bpy.data.filepath:
        raise ValueError("使用相对路径前请先保存工程")
    path = Path(bpy.path.abspath(filepath))
    if not path.is_absolute() or str(path).startswith("\\\\") or ".." in path.parts:
        raise ValueError("请选择完整的本地文件路径")
    suffix = path.suffix.lower()
    if suffix not in {".hdr", ".exr"}:
        raise ValueError("仅支持 HDR 和单层 EXR 环境贴图")
    if (len(os.fsencode(path)) >= 1024 or len(os.fsencode(path.name)) >= 256
            or len(os.fsencode(path.parent)) + 1 >= 768):
        raise ValueError("文件路径过长")
    for entry in (*reversed(path.parents), path):
        meta = entry.lstat()
        if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 0x400:
            raise ValueError("请直接选择文件，不要使用链接")
    if not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size <= _ENV045_LIMIT:
        raise ValueError("环境贴图必须是 136 MiB 以内的非空普通文件")

    def identity(s):
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns

    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or identity(meta) != identity(before):
            raise ValueError("环境贴图已变动，请重新选择")
        data = stream.read(before.st_size + 1)
        if (len(data) != before.st_size or identity(before) != identity(os.fstat(stream.fileno()))
                or identity(before) != identity(path.lstat())):
            raise ValueError("环境贴图读取不完整或已变动")
    return suffix, data


def _env045_size(w, h):
    if not (1 <= w <= 8192 and 1 <= h <= 4096 and w*h <= 8388608):
        raise ValueError("贴图尺寸超限，建议选用 4096 × 2048 或更小的经纬图")
    return w, h


def _env045_hdr(data):
    import re
    error = "请选择完整的 Radiance RGBE 经纬图"
    first = data.find(b"\n\n", 0, 16384)
    header = data[:first].splitlines() if first >= 0 else []
    if (not header or header[0] not in {b"#?RADIANCE", b"#?RGBE"} or
            [s for s in header if s.startswith(b"FORMAT=")] != [b"FORMAT=32-bit_rle_rgbe"]):
        raise ValueError(error)
    begin = first + 2
    end = data.find(b"\n", begin, begin + 100)
    match = re.fullmatch(rb"-Y[ \t]+([0-9]{1,7})[ \t]+\+X[ \t]+([0-9]{1,7})", data[begin:end]) if end > begin else None
    if not match:
        raise ValueError(error)
    width, height = _env045_size(int(match[2]), int(match[1]))
    pos = end + 1
    marker = b"\x02\x02" + width.to_bytes(2, "big")
    if width < 8 or data[pos:pos+4] != marker:
        if width>=8 and data[pos:pos+2]==b"\x02\x02" and pos+2<len(data) and data[pos+2]<128:
            raise ValueError(error)
        if len(data)-pos != 4*width*height:
            raise ValueError(error)
        # Do not pass legacy repeat markers through as ordinary raw RGBE samples.
        i = data.find(b"\x01\x01\x01", pos)
        while i >= 0:
            if (i-pos) % 4 == 0:
                raise ValueError(error)
            i = data.find(b"\x01\x01\x01", i+1)
    else:
        for _ in range(height):
            if data[pos:pos+4] != marker:
                raise ValueError(error)
            pos += 4
            for _ in range(4):
                remain = width
                while remain:
                    if pos >= len(data):
                        raise ValueError(error)
                    tag = data[pos]
                    amount = tag-128 if tag > 128 else tag
                    if not 0 < amount <= remain:
                        raise ValueError(error)
                    remain -= amount
                    pos += 2 if tag > 128 else 1 + amount
        if pos != len(data):
            raise ValueError(error)
    return width, height


def _env045_exr(path, data):
    import struct
    from types import SimpleNamespace
    from zz_ohos_render_copy import check_exr, _LOSSLESS

    error = "请选择完整的单层 RGB 或 RGBA 扫描线 EXR，支持 NONE、RLE、ZIPS、ZIP 和 PIZ"
    if len(data) < 128 or data[:8] not in (bytes.fromhex("762f310102000000"), bytes.fromhex("762f310102040000")):
        raise ValueError(error)
    fields = {}
    pos = 8
    while pos < len(data) and data[pos]:
        end = data.find(b"\0", pos, pos + 256)
        type_end = data.find(b"\0", end + 1, end + 257)
        if end < pos or type_end <= end+1 or type_end+5 > len(data):
            raise ValueError(error)
        key = data[pos:end]
        size = int.from_bytes(data[type_end+1:type_end+5], "little")
        pos = type_end + 5
        if (key in fields or key in {b"multiView", b"view", b"tiles"} or len(fields) > 1024
                or pos+size > min(len(data), 1024*1024)):
            raise ValueError(error)
        fields[key] = data[pos:pos+size]
        pos += size
    window = fields.get(b"dataWindow", b"")
    if len(window) != 16 or window != fields.get(b"displayWindow"):
        raise ValueError(error)
    x,y,xmax,ymax = struct.unpack("<4i", window)
    if x or y:
        raise ValueError(error)
    width, height = _env045_size(xmax+1, ymax+1)
    channels = fields.get(b"channels", b"")
    if len(channels) not in {55,73}:
        raise ValueError(error)
    mode = "RGBA" if len(channels)==73 else "RGB"
    bits = 16*int.from_bytes(channels[2:6], "little")
    codec = next((k for k,(code,_) in _LOSSLESS.items() if fields.get(b"compression")==bytes([code])), None)
    if not codec or bits not in {16,32}:
        raise ValueError(error)
    settings = SimpleNamespace(color_mode=mode, color_depth=str(bits), exr_codec=codec)
    try:
        dims = check_exr(path, settings)
    except (ValueError, struct.error) as exc:
        raise ValueError(error) from exc
    if dims != (width,height):
        raise ValueError(error)
    if codec in {"ZIP","ZIPS"}:
        import zlib
        rows = _LOSSLESS[codec][1]
        for j in range((height+rows-1)//rows):
            block, = struct.unpack_from("<Q", data, pos+1+j*8)
            first,count = struct.unpack_from("<iI", data, block)
            expected = min(height-first,rows)*width*len(mode)*(bits//8)
            if count == expected:
                continue
            decoder = zlib.decompressobj()
            try:
                raw = decoder.decompress(data[block+8:block+8+count], expected+1)
            except zlib.error as exc:
                raise ValueError(error) from exc
            if len(raw)!=expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                raise ValueError(error)
    return dims


def _env045_image(filepath):
    from array import array
    import hashlib
    import math
    from pathlib import Path
    import tempfile

    suffix,data = _env045_source(filepath)
    image = None
    try:
        # Decode the exact bytes that will be packed, with no second open of the selected source.
        with tempfile.TemporaryDirectory(prefix="jz_env045_") as tmp:
            path = Path(tmp) / ("source"+suffix)
            with path.open("xb") as output:
                if output.write(data) != len(data):
                    raise OSError("Short environment write")
            dims = _env045_hdr(data) if suffix==".hdr" else _env045_exr(path,data)
            image = bpy.data.images.load(str(path), check_existing=False)
            fmt = "HDR" if suffix==".hdr" else "OPEN_EXR"
            if (image.source!="FILE" or image.type!="IMAGE" or tuple(image.size)!=dims
                    or image.file_format!=fmt or not image.is_float or image.is_multiview
                    or image.is_stereo_3d or image.is_dirty or image.packed_file):
                raise ValueError("环境贴图解码失败，或不是单视图浮点图像")
            if len(image.pixels) != dims[0]*dims[1]*4:
                raise ValueError("环境贴图像素不完整")
            pixels = array("f",[0.0])*len(image.pixels)
            image.pixels.foreach_get(pixels)
            if not all(map(math.isfinite,pixels)):
                raise ValueError("环境贴图包含非有限像素")
            del pixels
            token = hashlib.sha256(data).hexdigest()
            image.name = "环境光 " + token[:12]
            image.filepath_raw = "//JinzhaoEnvironment/" + token + suffix
            image.pack(data=data, data_len=len(data))
            if (not image.packed_file or image.packed_file.size!=len(data) or image.is_dirty
                    or image.packed_file.data!=data or len(image.packed_files)!=1):
                raise ValueError("环境贴图内嵌校验失败")
        return image
    except Exception:
        if image is not None and not image.users:
            bpy.data.images.remove(image,do_unlink=False)
        raise


def _env045_editable(scene):
    return bool(scene and scene.is_editable and not scene.library and not scene.override_library)


def _env045_build(world, image, strength, rotation):
    if not world.use_nodes:
        world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()

    def node(name,x):
        item = tree.nodes.new(name)
        item.location = (x,0)
        return item

    def socket(group,name):
        return next(s for s in group if s.identifier==name and not s.is_unavailable)

    coords = node("ShaderNodeTexCoord", -980)
    mapping = node("ShaderNodeMapping", -750)
    env = node("ShaderNodeTexEnvironment", -470)
    background = node("ShaderNodeBackground", -110)
    out = node("ShaderNodeOutputWorld", 170)
    mapping.vector_type = "POINT"
    socket(mapping.inputs,"Rotation").default_value[2] = rotation
    env.image = image
    env.projection = "EQUIRECTANGULAR"
    socket(background.inputs,"Strength").default_value = strength
    for a,src,b,dst in [(coords,"Generated",mapping,"Vector"), (mapping,"Vector",env,"Vector"),
                        (env,"Color",background,"Color"), (background,"Background",out,"Surface")]:
        tree.links.new(socket(a.outputs,src),socket(b.inputs,dst))
    if len(tree.links)!=4 or not all(link.is_valid for link in tree.links):
        raise ValueError("无法连接环境节点")


def _env045_apply(scene, filepath, strength=1.0, rotation=0.0):
    import math
    if not _env045_editable(scene):
        raise ValueError("请使用可编辑的本地场景")
    if not (math.isfinite(strength) and 0.0<=strength<=10000.0 and math.isfinite(rotation)):
        raise ValueError("请输入有效的环境强度和旋转角度")
    old = scene.world
    image = world = None
    try:
        image = _env045_image(filepath)
        world = bpy.data.worlds.new("今朝环境光")
        world[_ENV045_MARK] = "previous" if old is not None else "empty"
        if old is not None:
            world[_ENV045_OLD] = old
            if world.get(_ENV045_OLD) != old:
                raise ValueError("旧世界引用未能保存")
        _env045_build(world,image,strength,rotation)
        if scene.world != old or not _env045_editable(scene):
            raise ValueError("场景已变化，请重新选择环境贴图")
        scene.world = world
        if scene.world != world:
            raise ValueError("无法应用新世界")
        return world
    except Exception:
        if world is not None and scene.world == world:
            scene.world = old
        if world is not None and not world.users:
            bpy.data.worlds.remove(world,do_unlink=False)
        if image is not None and not image.users:
            bpy.data.images.remove(image,do_unlink=False)
        raise


def _env045_previous(scene):
    if not _env045_editable(scene):
        raise ValueError("请使用可编辑的本地场景")
    world = scene.world
    if not world or world.library or world.override_library:
        raise ValueError("当前世界没有可恢复的环境记录")
    marker = world.get(_ENV045_MARK)
    previous = world.get(_ENV045_OLD)
    if marker=="empty" and previous is None:
        return None
    if (marker!="previous" or not isinstance(previous,bpy.types.World) or previous==world
            or previous.is_missing):
        raise ValueError("旧世界已不可用，当前环境保持不变")
    return previous


class SCENE_OT_jinzhao_environment045(bpy.types.Operator):
    bl_idname = "scene.jinzhao_environment045"
    bl_label = "载入 HDR / EXR 环境光"
    bl_description = "将本地经纬贴图内嵌到独立世界。推荐 4096 × 2048 或更小"
    bl_options = {"REGISTER","UNDO"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})
    token: bpy.props.StringProperty(options={"HIDDEN","SKIP_SAVE"})
    filter_glob: bpy.props.StringProperty(default="*.hdr;*.exr;*.HDR;*.EXR", options={"HIDDEN","SKIP_SAVE"})
    strength: bpy.props.FloatProperty(name="环境强度", default=1.0, min=0.0, max=10000.0, soft_max=10.0)
    rotation: bpy.props.FloatProperty(name="水平旋转", default=0.0, subtype="ANGLE")

    @classmethod
    def poll(cls,context):
        return _env045_editable(context.scene)

    def invoke(self,context,event):
        if self.token:
            return self.execute(context)
        from zz_ohos_modeling import projects
        import os
        if not self.filepath:
            directory = projects()
            if os.path.isdir(directory):
                self.filepath = os.path.join(directory,"")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self,context):
        try:
            path = self.filepath
            if self.token:
                import re
                from zz_ohos_imports0310 import resolve_copy
                if path or not re.fullmatch(r"Import-0312_[a-zA-Z0-9_-]{6}/source\.(hdr|exr)", self.token):
                    raise ValueError("请从系统导入列表重新选择环境贴图")
                path = str(resolve_copy(self.token))
            _env045_apply(context.scene,path,self.strength,self.rotation)
        except ValueError as exc:
            self.report({"WARNING"},str(exc))
            return {"CANCELLED"}
        except Exception:
            self.report({"WARNING"},"无法载入或内嵌环境贴图，请检查文件、可用内存和目录权限")
            return {"CANCELLED"}
        self.report({"INFO"},"已内嵌环境贴图，可在渲染菜单恢复上一个世界")
        return {"FINISHED"}


class SCENE_OT_jinzhao_restore_environment045(bpy.types.Operator):
    bl_idname = "scene.jinzhao_restore_environment045"
    bl_label = "恢复上一个世界"
    bl_description = "恢复载入环境光之前的世界，不修改其他场景和已有节点"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls,context):
        try:
            _env045_previous(context.scene)
        except (AttributeError,ReferenceError,TypeError,ValueError):
            return False
        return True

    def execute(self,context):
        try:
            context.scene.world = _env045_previous(context.scene)
        except (AttributeError,ReferenceError,RuntimeError,TypeError,ValueError):
            self.report({"WARNING"},"无法恢复上一个世界")
            return {"CANCELLED"}
        return {"FINISHED"}


def _env045_menu(self,context):
    self.layout.separator()
    self.layout.operator("scene.jinzhao_environment045",icon="WORLD")
    self.layout.operator("scene.jinzhao_restore_environment045",icon="LOOP_BACK")


def _env045_register():
    bpy.utils.register_class(SCENE_OT_jinzhao_environment045)
    try:
        bpy.utils.register_class(SCENE_OT_jinzhao_restore_environment045)
    except Exception:
        bpy.utils.unregister_class(SCENE_OT_jinzhao_environment045)
        raise


def _env045_unregister():
    bpy.utils.unregister_class(SCENE_OT_jinzhao_restore_environment045)
    bpy.utils.unregister_class(SCENE_OT_jinzhao_environment045)


# SPDX-License-Identifier: GPL-3.0-or-later
# Frame evaluated world-space bounds without reusing or editing a camera ID.
def _camera_targets046(context):
    from math import isfinite
    from mathutils import Vector
    scene = context.scene
    render = scene.render
    if context.mode != 'OBJECT' or bpy.app.is_job_running('RENDER'):
        raise ValueError("请在物体模式且渲染结束后操作")
    if scene.library or scene.override_library or not scene.is_editable:
        raise ValueError("请选择可编辑的本地场景")
    if render.use_multiview or (render.use_border and
            (render.border_min_x, render.border_min_y, render.border_max_x, render.border_max_y)
            != (0, 0, 1, 1)):
        raise ValueError("请先关闭多视图或局部渲染边框")
    if any(marker.camera and marker.frame <= scene.frame_current for marker in scene.timeline_markers):
        raise ValueError("当前帧已有标记绑定相机，请先检查时间线")
    layer = context.view_layer
    wanted = {x for x in layer.objects.selected if x.type == 'MESH'}
    if not wanted or wanted != {x for x in context.selected_objects if x.type == 'MESH'}:
        raise ValueError("请选择可见网格，并检查隐藏的旧选区")
    space = context.space_data
    if getattr(space, 'type', '') != 'VIEW_3D':
        space = None
        if context.screen and any(a.type == 'VIEW_3D' and a.spaces.active.local_view
                                  for a in context.screen.areas):
            raise ValueError("请在对应的局部视图中取景")
    enabled = set()
    pending = [layer.layer_collection]
    while pending:
        branch = pending.pop()
        if not branch.exclude and not branch.collection.hide_render:
            enabled.add(branch.collection)
            pending.extend(branch.children)
    graph = context.evaluated_depsgraph_get()
    points = []
    for obj in sorted(wanted, key=lambda x: x.name_full):
        visible = (obj.visible_get(view_layer=layer, viewport=space) if space else
                   obj.visible_get(view_layer=layer))
        if (not visible or obj.is_missing or not obj.data or obj.data.is_missing or
                obj.hide_render or not enabled.intersection(obj.users_collection)):
            raise ValueError("请检查所选网格的可见性与渲染开关")
        item = obj.evaluated_get(graph)
        if not item.data or not item.data.vertices:
            raise ValueError("有网格求值后为空，无法取景")
        points.extend(item.matrix_world @ Vector(v) for v in item.bound_box)
    if not all(isfinite(v) for point in points for v in point):
        raise ValueError("网格范围无效，请检查物体变换")
    if scene.camera:
        basis = scene.camera.evaluated_get(graph).matrix_world.to_3x3()
        if not basis.determinant() or not all(isfinite(v) for row in basis for v in row):
            raise ValueError("当前相机方向无效，请检查相机变换")
        rotation = basis.to_quaternion().normalized()
    else:
        rotation = Vector((-4, 6, -3)).to_track_quat('-Z', 'Y')
    return points, rotation, space


def _camera_matrices046(context, camera):
    # Check both the configured dimensions and the integer raster after percentage scaling.
    render = context.scene.render
    sizes = {(render.resolution_x, render.resolution_y),
             (render.resolution_x * render.resolution_percentage // 100,
              render.resolution_y * render.resolution_percentage // 100)}
    if any(min(size) < 1 for size in sizes):
        raise ValueError("请检查输出分辨率和缩放比例")
    graph = context.evaluated_depsgraph_get()
    return [camera.calc_matrix_camera(graph, x=x, y=y, scale_x=render.pixel_aspect_x,
                                      scale_y=render.pixel_aspect_y) for x, y in sizes]


def _camera_fit046(context, camera, points, rotation, margin, focus_distance):
    from math import isfinite
    from mathutils import Vector
    data = camera.data
    inverse = rotation.inverted()
    anchor = points[0]
    local = [inverse @ (p - anchor) for p in points]
    low = Vector(tuple(min(axis) for axis in zip(*local)))
    high = Vector(tuple(max(axis) for axis in zip(*local)))
    mid = (low + high) * 0.5
    radius = (high - low).length * 0.5
    if not isfinite(radius) or radius <= 0:
        raise ValueError("选中范围过小，无法取景")
    corners = [p - mid for p in local]
    context.view_layer.update()
    matrices = _camera_matrices046(context, camera)
    sx, sy = [max(abs(m[i][i]) for m in matrices) for i in (0, 1)]
    inner = 1.0 - 2.0 * margin
    def extent(p):
        return max(abs(p.x)*sx, abs(p.y)*sy) / inner
    if data.type == 'PERSP':
        # Points closer to the camera need additional clearance.
        distance = max(max(p.z + extent(p) for p in corners),
                       high.z - mid.z + radius * 0.05) + radius * 1e-5
    else:
        data.ortho_scale = max(max(extent(p) for p in corners), radius * 0.01) * 1.00001
        distance = radius * 2.5
    if not isfinite(distance) or distance <= 0:
        raise ValueError("相机距离无效")
    camera.rotation_mode = 'QUATERNION'
    camera.rotation_quaternion = rotation
    camera.location = anchor + rotation @ (mid + Vector((0, 0, distance)))
    near, far = distance - max(p.z for p in corners), distance - min(p.z for p in corners)
    data.clip_end = far * 2
    data.clip_start = near * 0.25
    data.dof.focus_distance = focus_distance or distance
    context.view_layer.update()
    return inner


def _camera_verify046(context, camera, points, inner):
    from math import isfinite
    view = camera.matrix_world.inverted()
    matrices = _camera_matrices046(context, camera)
    for p in points:
        coord = view @ p
        if not camera.data.clip_start < -coord.z < camera.data.clip_end:
            raise ValueError("相机裁剪范围不足，请检查场景尺寸")
        for matrix in matrices:
            clip = matrix @ coord.to_4d()
            if (not all(isfinite(v) for v in clip) or clip.w <= 0 or
                    max(abs(clip.x), abs(clip.y)) > (inner + 1e-5) * clip.w):
                raise ValueError("无法保证完整取景，请检查坐标精度与输出比例")


class _CameraUndo046(RuntimeError):
    pass


def _camera_create046(context, projection, lens, margin, dof, fstop, focus_distance):
    from math import isfinite
    if (projection not in {'PERSP', 'ORTHO'} or not 0 <= margin <= 0.40000001 or
            not all(isfinite(v) for v in (lens, fstop, focus_distance)) or
            not 1 <= lens <= 1000 or not 0.1 <= fstop <= 128 or focus_distance < 0):
        raise ValueError("请检查镜头、留白和对焦参数")
    points, rotation, space = _camera_targets046(context)
    scene = context.scene
    old = scene.camera
    data = camera = None
    try:
        data = bpy.data.cameras.new("今朝3D · 自动取景")
        data.type, data.lens, data.ortho_scale = projection, lens, 1.0
        data.dof.use_dof, data.dof.aperture_fstop = dof, fstop
        camera = bpy.data.objects.new("今朝3D · 自动取景", data)
        scene.collection.objects.link(camera)
        inner = _camera_fit046(context, camera, points, rotation, margin, focus_distance)
        if space and space.local_view:
            camera.local_view_set(space, True)
            if not camera.local_view_get(space):
                raise ValueError("无法在局部视图添加相机")
        scene.camera = camera
        context.view_layer.update()
        if scene.camera != camera:
            raise ValueError("当前场景无法切换相机")
        _camera_verify046(context, camera, points, inner)
        return camera.name
    except Exception:
        try:
            if scene.camera != old:
                scene.camera = old
            if camera:
                bpy.data.objects.remove(camera, do_unlink=True)
            if data:
                bpy.data.cameras.remove(data)
            if scene.camera != old:
                raise RuntimeError("相机状态未恢复")
        except Exception as exc:
            raise _CameraUndo046("请撤销并检查原相机和场景设置") from exc
        raise


class SCENE_OT_jinzhao_camera046(bpy.types.Operator):
    bl_idname = 'scene.jinzhao_camera046'
    bl_label = "今朝3D · 自动取景"
    bl_description = "沿当前相机方向为所选网格新建场景相机，保留旧相机。无相机时使用斜视角"
    bl_options = {'REGISTER', 'UNDO'}
    projection: bpy.props.EnumProperty(name="投影", items=(
        ('PERSP', "透视", "按镜头焦距取景"), ('ORTHO', "正交", "按正交范围取景")),
        default='PERSP', options={'SKIP_SAVE'})
    lens: bpy.props.FloatProperty(name="焦距 (mm)", default=50.0, min=1.0, max=1000.0,
                                  soft_max=200.0, options={'SKIP_SAVE'})
    margin: bpy.props.FloatProperty(name="每侧留白", default=0.08, min=0.0, max=0.4,
                                    subtype='FACTOR', options={'SKIP_SAVE'})
    dof: bpy.props.BoolProperty(name="景深", default=False, options={'SKIP_SAVE'})
    fstop: bpy.props.FloatProperty(name="光圈值", min=0.1, max=128.0, soft_max=32.0,
                                   default=2.8, options={'SKIP_SAVE'})
    focus_distance: bpy.props.FloatProperty(name="对焦距离", description="零表示对焦到选中范围中心",
                                            subtype='DISTANCE', unit='LENGTH', default=0.0,
                                            min=0.0, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and not bpy.app.is_job_running('RENDER')

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=340)

    def draw(self, context):
        self.layout.prop(self, 'projection')
        if self.projection == 'PERSP':
            self.layout.prop(self, 'lens')
        self.layout.prop(self, 'margin')
        self.layout.prop(self, 'dof')
        if self.dof:
            self.layout.prop(self, 'fstop')
            self.layout.prop(self, 'focus_distance')

    def execute(self, context):
        try:
            name = _camera_create046(context, self.projection, self.lens, self.margin,
                                     self.dof, self.fstop, self.focus_distance)
        except _CameraUndo046 as exc:
            self.report({'WARNING'}, str(exc))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "已切换至新相机 " + name)
        return {'FINISHED'}


def _passes046_ok(context):
    scene = context.scene
    win = context.window
    return bool(scene and win and scene == win.scene and scene.is_editable and not scene.library
                and not scene.override_library and context.mode == 'OBJECT' and context.view_layer
                and context.view_layer == win.view_layer and not bpy.app.is_job_running('RENDER')
                and scene.render.engine in {'CYCLES', 'BLENDER_EEVEE_NEXT', 'BLENDER_EEVEE'})


def _passes046_enable(layer):
    layer.use_pass_z = True
    layer.use_pass_normal = True
    if not (layer.use_pass_z and layer.use_pass_normal):
        raise ValueError("当前引擎无法开启深度和法线通道")


def _passes046(context, copy_layer):
    if not _passes046_ok(context):
        raise ValueError("请在本地可编辑场景的物体模式下使用 EEVEE 或 Cycles")
    scene, win, old = context.scene, context.window, context.view_layer
    if not copy_layer and not old.use:
        raise ValueError("当前视图层已停用，请先允许渲染该层")
    saved = old.use_pass_z, old.use_pass_normal
    if not copy_layer and all(saved):
        raise ValueError("当前视图层已开启这两个通道")
    if not copy_layer and any(old.is_property_readonly(k) for k in ('use_pass_z', 'use_pass_normal')):
        raise ValueError("当前视图层的通道设置只读")
    before = {v.as_pointer() for v in scene.view_layers}
    target = old
    owned = None
    try:
        if copy_layer:
            if not bpy.ops.scene.view_layer_add.poll():
                raise ValueError("当前无法复制视图层")
            result = bpy.ops.scene.view_layer_add('EXEC_DEFAULT', False, type='COPY')
            target = win.view_layer
            if result == {'FINISHED'} and target.as_pointer() not in before:
                owned = target
            if (result != {'FINISHED'} or target.as_pointer() in before
                    or len(scene.view_layers) != len(before) + 1):
                raise ValueError("复制视图层未完成")
            target.name = "今朝3D · 深度与法线"
            target.use = True
            if win.view_layer != target or not target.use:
                raise ValueError("复制后无法切换到新视图层")
        _passes046_enable(target)
        return target.name
    except Exception:
        if copy_layer:
            win.view_layer = old
            if owned is not None:
                scene.view_layers.remove(owned)
        else:
            old.use_pass_z, old.use_pass_normal = saved
        raise


class SCENE_OT_jinzhao_passes046(bpy.types.Operator):
    bl_idname = 'scene.jinzhao_passes046'
    bl_label = "启用深度和法线通道"
    bl_description = "为当前视图层或新副本启用 Z 深度和法线。额外启用的视图层会增加渲染时间"
    bl_options = {'REGISTER', 'UNDO'}

    copy_layer: bpy.props.BoolProperty(name="复制当前视图层", default=False, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return _passes046_ok(context)

    def execute(self, context):
        try:
            name = _passes046(context, self.copy_layer)
        except Exception as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"{name} 已启用深度和法线，请重新渲染")
        return {'FINISHED'}


class OHOS_MT_passes046(bpy.types.Menu):
    bl_label = "视图层与通道"

    def draw(self, context):
        col = self.layout.column()
        col.label(text=context.view_layer.name, translate=False)
        col.operator("scene.jinzhao_passes046", text="当前层启用深度与法线").copy_layer = False
        col.operator("scene.jinzhao_passes046", text="复制当前层并启用深度与法线").copy_layer = True
        col.separator()
        controls = col.column()
        controls.enabled = _passes046_ok(context)
        controls.prop(context.view_layer, "use_pass_z", text="深度")
        controls.prop(context.view_layer, "use_pass_normal", text="法线")


# SPDX-License-Identifier: GPL-3.0-or-later
# Blender 4.5 owns an embedded tree. Blender 5 assigns a separate compositor group.
_CMP046_KEY = "_jinzhao_composite_046"
_CMP046_SOURCE = "CompositorNodeRLayers"
_CMP046_EV = "CompositorNodeExposure"
_CMP046_OUTPUT = "CompositorNodeComposite"
_CMP046_REFUSE = "已有自定义合成图或节点已修改，请在合成器中编辑原图"


def _cmp046_require(value, message=_CMP046_REFUSE):
    if not value:
        raise ValueError(message)


def _cmp046_editable(scene):
    return bool(scene and scene.is_editable and not scene.library and not scene.override_library
                and not bpy.app.is_job_running("RENDER"))


def _cmp046_group(scene):
    return hasattr(scene, "compositing_node_group")


def _cmp046_tree(scene):
    return scene.compositing_node_group if _cmp046_group(scene) else scene.node_tree


def _cmp046_socket(sockets, identifier):
    for item in sockets:
        if item.identifier == identifier and item.enabled and not item.is_unavailable:
            return item
    raise ValueError("当前视图层缺少必要的图像通道或曝光输入")


def _cmp046_edge(a, b):
    return any(link.is_valid and not link.is_muted and link.from_socket == a and link.to_socket == b
               for link in b.links)


def _cmp046_connect(tree, a, b):
    if not _cmp046_edge(a, b):
        tree.links.new(a, b, verify_limits=True)
    _cmp046_require(_cmp046_edge(a, b), "无法连接合成节点")


def _cmp046_safe_tree(tree):
    _cmp046_require(tree and tree.bl_idname == "CompositorNodeTree" and tree.is_editable
                    and not tree.library and not tree.override_library and not tree.animation_data
                    and not any(n.parent or n.mute for n in tree.nodes))


def _cmp046_default(tree, scene, pair=()):
    # 4.5.9 ED_node_composit_default links Render Layers -> Reroute -> Composite and Viewer.
    # Only replace the Composite input. Never replace the old source or touch the Viewer.
    _cmp046_safe_tree(tree)
    original = [n for n in tree.nodes if n not in pair]
    by_type = {n.bl_idname:n for n in original}
    _cmp046_require(len(original) == 4 and len(tree.links) == (4 if pair else 3)
                    and set(by_type) == {_CMP046_SOURCE, "NodeReroute", "CompositorNodeViewer", _CMP046_OUTPUT})
    source, route = by_type[_CMP046_SOURCE], by_type["NodeReroute"]
    out, viewer = by_type[_CMP046_OUTPUT], by_type["CompositorNodeViewer"]
    _cmp046_require(source.scene == scene and _cmp046_edge(source.outputs[0], route.inputs[0])
                    and _cmp046_edge(route.outputs[0], viewer.inputs[0]))
    if not pair:
        _cmp046_require(_cmp046_edge(route.outputs[0], out.inputs[0]))
    return out, route.outputs[0]


def _cmp046_state(scene):
    tree = _cmp046_tree(scene)
    if not tree:
        return None
    marked = [n for n in tree.nodes if _CMP046_KEY in n]
    if not marked:
        return None
    _cmp046_safe_tree(tree)
    _cmp046_require(len(marked) == 2 and {n.bl_idname for n in marked} == {_CMP046_SOURCE, _CMP046_EV})
    src = next(n for n in marked if n.bl_idname == _CMP046_SOURCE)
    ev = next(n for n in marked if n.bl_idname == _CMP046_EV)
    flags = ev[_CMP046_KEY]
    group = _cmp046_group(scene)
    _cmp046_require(isinstance(flags, str) and flags in (("G0","G1") if group else ("E00","E01","E10","E11"))
                    and src[_CMP046_KEY] == "source" and src.scene == scene
                    and all(set(n.keys()) == {_CMP046_KEY} and not n.label for n in marked))
    if group:
        _cmp046_require(tree.users == 1 and len(tree.nodes) == 3 and len(tree.links) == 2
                        and len(tree.interface.items_tree) == 1)
        out = next((n for n in tree.nodes if n.bl_idname == "NodeGroupOutput"), None)
        _cmp046_require(out and out.is_active_output and out.inputs[0].type == "RGBA")
        previous = None
    else:
        out, previous = _cmp046_default(tree, scene, (src, ev))
    _cmp046_require(_cmp046_edge(src.outputs[0], _cmp046_socket(ev.inputs, "Image"))
                    and _cmp046_edge(_cmp046_socket(ev.outputs, "Image"), out.inputs[0]))
    return tree, src, ev, out, previous, flags


def _cmp046_ready(scene):
    try:
        return _cmp046_editable(scene) and _cmp046_state(scene) is not None
    except (AttributeError, IndexError, KeyError, ReferenceError, RuntimeError, TypeError, ValueError):
        return False


def _cmp046_branch(tree, scene, layer, exposure, out, flags, created):
    src = tree.nodes.new(_CMP046_SOURCE)
    created.append(src)
    ev = tree.nodes.new(_CMP046_EV)
    created.append(ev)
    src[_CMP046_KEY] = "source"
    ev[_CMP046_KEY] = flags
    src.select = ev.select = False
    src.location = (out.location.x-620, out.location.y+440)
    ev.location = (out.location.x-255, out.location.y+440)
    if src.scene != scene:
        src.scene = scene
    src.layer = layer.name
    _cmp046_require(src.scene == scene and src.layer == layer.name, "未能绑定当前视图层")
    image = src.outputs[0]
    _cmp046_require(image.type == "RGBA" and image.enabled and not image.is_unavailable,
                    "当前视图层缺少 Combined 图像")
    _cmp046_socket(ev.inputs, "Exposure").default_value = exposure
    _cmp046_connect(tree, image, _cmp046_socket(ev.inputs, "Image"))
    _cmp046_connect(tree, _cmp046_socket(ev.outputs, "Image"), out.inputs[0])


def _cmp046_ensure(scene, layer, exposure):
    import math
    _cmp046_require(_cmp046_editable(scene), "请使用可编辑的本地场景，等待渲染结束")
    _cmp046_require(layer and scene.view_layers.get(layer.name) == layer
                    and layer.use and layer.use_pass_combined, "请启用当前视图层和 Combined 图像通道")
    _cmp046_require(math.isfinite(exposure) and -10 <= exposure <= 10, "曝光范围为 −10 至 +10 EV")
    if scene.render.use_sequencer and scene.sequence_editor and len(scene.sequence_editor.strips_all):
        raise ValueError("场景启用了序列编辑器，请先确认渲染来源")
    group = _cmp046_group(scene)
    state = _cmp046_state(scene)
    original = scene.render.use_compositing
    enabled = None if group else scene.use_nodes
    if state:
        tree, src, ev, out, previous, flags = state
        _cmp046_require(src.layer == layer.name, "视图层已改变，请先恢复原合成设置后再应用")
        value = _cmp046_socket(ev.inputs, "Exposure")
        old = value.default_value
        try:
            value.default_value = exposure
            if not group:
                scene.use_nodes = True
            scene.render.use_compositing = True
        except Exception:
            value.default_value = old
            if not group:
                scene.use_nodes = enabled
            scene.render.use_compositing = original
            raise
        return
    tree = _cmp046_tree(scene)
    if tree:
        _cmp046_require(not group)
        _cmp046_default(tree, scene)
    created = []
    previous = out = None
    try:
        if group:
            tree = bpy.data.node_groups.new("今朝曝光合成", "CompositorNodeTree")
            tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
            out = tree.nodes.new("NodeGroupOutput")
            out.location = (360, -250)
            flags = "G" + str(int(original))
        else:
            # Blender creates its default graph when use_nodes first becomes true.
            scene.use_nodes = True
            tree = scene.node_tree
            out, previous = _cmp046_default(tree, scene)
            flags = "E" + str(int(enabled)) + str(int(original))
        _cmp046_branch(tree, scene, layer, exposure, out, flags, created)
        if group:
            scene.compositing_node_group = tree
        scene.render.use_compositing = True
        _cmp046_require(_cmp046_state(scene) is not None, "未能校验合成图")
    except Exception:
        scene.render.use_compositing = original
        if group:
            if tree and scene.compositing_node_group == tree:
                scene.compositing_node_group = None
            if tree and not tree.users:
                bpy.data.node_groups.remove(tree, do_unlink=False)
        else:
            try:
                if previous is not None:
                    _cmp046_connect(tree, previous, out.inputs[0])
                for node in reversed(created):
                    tree.nodes.remove(node)
            finally:
                scene.use_nodes = enabled
        raise


def _cmp046_restore(scene):
    _cmp046_require(_cmp046_editable(scene), "当前场景不可编辑")
    state = _cmp046_state(scene)
    _cmp046_require(state, "没有可恢复的曝光合成设置")
    tree, src, ev, out, previous, flags = state
    original = scene.render.use_compositing
    group = _cmp046_group(scene)
    enabled = None if group else scene.use_nodes
    try:
        scene.render.use_compositing = flags[-1] == "1"
        if group:
            scene.compositing_node_group = None
            # Leave the detached group available in this session, including any edited values.
        else:
            scene.use_nodes = flags[1] == "1"
            _cmp046_connect(tree, previous, out.inputs[0])
    except Exception:
        scene.render.use_compositing = original
        if group:
            scene.compositing_node_group = tree
        else:
            scene.use_nodes = enabled
            _cmp046_connect(tree, _cmp046_socket(ev.outputs, "Image"), out.inputs[0])
        raise
    if not group:
        tree.nodes.remove(ev)
        tree.nodes.remove(src)


class SCENE_OT_jinzhao_composite046(bpy.types.Operator):
    bl_idname = "scene.jinzhao_composite046"
    bl_label = "合成曝光"
    bl_description = "在当前视图层应用曝光，保留原合成设置。已有自定义合成图时取消"
    bl_options = {"REGISTER","UNDO"}

    exposure: bpy.props.FloatProperty(name="曝光（EV）", default=0.0, min=-10.0, max=10.0,
                                      soft_min=-3.0, soft_max=3.0, precision=2)

    @classmethod
    def poll(cls, context):
        return _cmp046_editable(context.scene)

    def invoke(self, context, event):
        try:
            state = _cmp046_state(context.scene)
            if state:
                self.exposure = _cmp046_socket(state[2].inputs, "Exposure").default_value
        except Exception:
            self.report({"WARNING"}, _CMP046_REFUSE)
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        try:
            _cmp046_ensure(context.scene, context.view_layer, self.exposure)
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        except Exception:
            self.report({"WARNING"}, "无法设置合成曝光，请核对视图层与节点")
            return {"CANCELLED"}
        self.report({"INFO"}, "已应用合成曝光，可在渲染菜单恢复")
        return {"FINISHED"}


class SCENE_OT_jinzhao_restore_composite046(bpy.types.Operator):
    bl_idname = "scene.jinzhao_restore_composite046"
    bl_label = "恢复原合成设置"
    bl_description = "撤去今朝曝光分支并恢复启用状态，保留原节点与查看器"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return _cmp046_ready(context.scene)

    def execute(self, context):
        try:
            _cmp046_restore(context.scene)
        except Exception:
            self.report({"WARNING"}, "合成图已变化，请在合成器中确认节点和连接")
            return {"CANCELLED"}
        return {"FINISHED"}


# SPDX-License-Identifier: GPL-3.0-or-later
# Render Result belongs to its originating scene. Keep the two encodes private
# until both files pass the existing checks and the settings are restored.
def _dual_settings046(scene):
    fmt = scene.render.image_settings
    return (fmt.file_format, fmt.color_mode, fmt.color_depth, fmt.exr_codec,
            fmt.linear_colorspace_settings.name, fmt.color_management, scene.render.filepath)


def _dual_restore046(scene, state):
    fmt = scene.render.image_settings
    targets = ((fmt, 'file_format'), (fmt, 'color_mode'), (fmt, 'color_depth'),
               (fmt, 'exr_codec'), (fmt.linear_colorspace_settings, 'name'))
    failed = []
    for (owner, key), value in zip(targets, state):
        try:
            if getattr(owner, key) != value:
                setattr(owner, key, value)
        except Exception:
            failed.append(key)
    if failed or _dual_settings046(scene) != state:
        raise RuntimeError("输出设置恢复不完整，请核对渲染属性。未发布副本")


def _dual_linear046():
    # The RNA OVERRIDE setter copies the active OCIO scene-linear role.
    # Never toggle OVERRIDE on the user's settings: that would reset its view.
    probe = bpy.data.scenes.new('Jinzhao linear role')
    try:
        fmt = probe.render.image_settings
        fmt.color_management = 'OVERRIDE'
        name = fmt.linear_colorspace_settings.name
        if not name:
            raise ValueError("无法确定场景线性色彩空间")
        return name
    finally:
        bpy.data.scenes.remove(probe)


def _dual_encode046(scene, image, stage):
    fmt = scene.render.image_settings
    old = _dual_settings046(scene)

    slot = image.render_slots.active_index
    def writer(path):
        if (bpy.app.is_job_running('RENDER') or image.render_slots.active_index != slot or
                len(os.fsencode(path)) >= 1024 or len(os.fsencode(os.path.dirname(path))) >= 767):
            raise ValueError("请检查渲染状态、结果槽及工程路径长度")
        if old[4]:
            image.save_render(filepath=path, scene=scene)
            return
        # An empty RNA enum cannot be restored after changing file_format. Keep
        # the live Render Result's scene and request a local format in save_render.
        png = os.path.basename(path) == 'image.png'
        with bpy.context.temp_override(jinzhao_render_png_049=scene if png else None,
                                       jinzhao_render_exr_049=None if png else scene):
            image.save_render(filepath=path, scene=scene)
    if not old[4]:
        from types import SimpleNamespace
        if scene != bpy.context.scene:
            raise ValueError("请选择当前渲染场景")
        png, size = write_copy(stage, writer, omit_path=True)
        with png.open('rb') as stream:
            stream.seek(24)
            if stream.read(2) != bytes((8, 6)):
                raise ValueError("PNG 预览需要 8 位 RGBA")
        expected = SimpleNamespace(color_mode='RGBA', color_depth='32', exr_codec='ZIP')
        exr, actual = write_copy(stage, writer, expected, omit_path=True)
        if (size != actual or image.render_slots.active_index != slot or
                scene != bpy.context.scene or _dual_settings046(scene) != old):
            raise ValueError("输出参数、场景或结果槽已变化")
        return (png, exr), size
    linear = _dual_linear046() if old[5] == 'OVERRIDE' else None
    try:
        fmt.file_format = 'PNG'
        fmt.color_mode = 'RGBA'
        fmt.color_depth = '8'
        png, size = write_copy(stage, writer, omit_path=True)
        fmt.file_format = 'OPEN_EXR'
        fmt.color_mode = 'RGBA'
        fmt.color_depth = '32'
        fmt.exr_codec = 'ZIP'
        if linear is not None:
            fmt.linear_colorspace_settings.name = linear
            if fmt.linear_colorspace_settings.name != linear:
                raise ValueError("无法设置场景线性色彩空间")
        exr, actual = write_copy(stage, writer, fmt, omit_path=True)
        if size != actual or image.render_slots.active_index != slot:
            raise ValueError("两个副本的尺寸或渲染结果槽不一致")
    finally:
        _dual_restore046(scene, old)
    return (png, exr), size


def _dual_stamp046(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _dual_install046(source, dest, created):
    # link() publishes a complete file and fails on an existing destination.
    # On app filesystems without hard links, fall back to exclusive creation.
    import errno
    before = source.lstat()
    if source.is_symlink() or not source.is_file() or before.st_size <= 0:
        raise ValueError("临时副本不可用")
    try:
        if os.name == 'nt':
            # Windows rename refuses an existing destination. POSIX rename
            # would overwrite it, so use a non-replacing link there.
            os.rename(source, dest)
        else:
            os.link(source, dest)
    except (AttributeError, NotImplementedError):
        pass
    except OSError as exc:
        if exc.errno not in {errno.EACCES, errno.EPERM, errno.ENOSYS, errno.EXDEV, errno.EOPNOTSUPP}:
            raise
    else:
        current = dest.lstat()
        if not os.path.samestat(before, current) or current.st_size != before.st_size:
            raise OSError("新副本已变动，请检查 " + dest.name)
        created[dest] = _dual_stamp046(current)
        return
    with source.open('rb') as reader, dest.open('xb', buffering=0) as writer:
        try:
            while data := reader.read(262144):
                if writer.write(data) != len(data):
                    raise OSError("写入副本不完整")
            os.fsync(writer.fileno())
            if os.fstat(writer.fileno()).st_size != before.st_size:
                raise OSError("副本大小不符")
        finally:
            created[dest] = _dual_stamp046(os.fstat(writer.fileno()))


def _dual_publish046(pair, targets):
    created = {}
    try:
        for source, dest in zip(pair, targets):
            _dual_install046(source, dest, created)
        for dest in targets:
            if _dual_stamp046(dest.lstat()) != created[dest]:
                raise OSError("发布时副本已变动")
    except Exception as exc:
        retained = []
        for dest, stamp in created.items():
            try:
                if _dual_stamp046(dest.lstat()) != stamp:
                    retained.append(dest.name)
                else:
                    dest.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                retained.append(dest.name)
        if retained:
            raise RuntimeError("未完成双份保存，请检查保留的文件 " + "、".join(retained)) from exc
        raise


def _dual_output046(scene):
    from zz_ohos_modeling import projects
    if bpy.app.is_job_running('RENDER'):
        raise ValueError("请等待渲染结束")
    fmt = scene.render.image_settings
    if (not scene.is_editable or scene.library or scene.override_library or scene.render.use_multiview or
            getattr(fmt, 'media_type', 'IMAGE') != 'IMAGE' or
            fmt.file_format in {'FFMPEG', 'AVI_RAW', 'AVI_JPEG', 'H264', 'XVID', 'THEORA'}):
        raise ValueError("请选择可编辑本地场景中的单视图静帧输出")
    if not getattr(bpy.app.build_options, 'image_openexr', False) or not hasattr(fmt, 'exr_codec'):
        raise ValueError("当前引擎不支持 OpenEXR")
    results = [im for im in bpy.data.images if im.type == 'RENDER_RESULT' and im.source == 'VIEWER']
    if len(results) != 1 or results[0].is_multiview:
        raise ValueError("请先渲染单视图图像")
    root = Path(projects())
    if not root.is_absolute() or root.is_symlink() or root.resolve() != root:
        raise ValueError("请检查工程目录")
    root.mkdir(parents=True, exist_ok=True)
    complete = False
    try:
        with tempfile.TemporaryDirectory(dir=root, prefix='.dual046-') as folder:
            stage = Path(folder)
            pair, size = _dual_encode046(scene, results[0], stage)
            stem = time.strftime('Render_%Y%m%d_%H%M%S_') + stage.name[len('.dual046-'):]
            targets = (root / (stem + '.png'), root / (stem + '.exr'))
            _dual_publish046(pair, targets)
            complete = True
    except Exception as exc:
        if complete:
            raise RuntimeError("两个副本已保存，临时目录清理未完成 " + stem) from exc
        raise
    return targets, size


class OHOS_OT_dual_output046(bpy.types.Operator):
    bl_idname = 'ohos.dual_output046'
    bl_label = "保存 PNG 预览与线性 EXR"
    bl_description = ("保存当前渲染结果的 8 位 PNG 和 32 位无损 ZIP EXR，均为 RGBA。"
                      "去除自动文件路径字段，保留可见水印和其他元数据")

    def execute(self, context):
        try:
            files, (w, h) = _dual_output046(context.scene)
        except Exception as exc:
            self.report({'WARNING'}, "双份保存提示 " + str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"已保存 {files[0].stem} 的 PNG 和 EXR（{w} × {h}），Ctrl Alt Shift S 分别导出")
        return {'FINISHED'}


# Cycles CPU viewport only. The final render uses separate sampling properties.
_CPUVIEW_KEY0410 = "_jinzhao_cycles_view_0410"
_CPUVIEW_FIELDS0410 = ("preview_samples", "use_preview_adaptive_sampling",
                       "preview_adaptive_threshold", "preview_adaptive_min_samples",
                       "use_preview_denoising")


def _cpuview_target0410(mode):
    import struct
    # A value assigned to a FloatProperty is read back at single precision.
    threshold = struct.unpack('f', struct.pack('f', 0.1))[0]
    return (64, True, threshold, {'BALANCED': 16, 'FAST': 8}[mode], False)


def _cpuview_status0410(cycles):
    return (tuple(getattr(cycles, key) for key in _CPUVIEW_FIELDS0410),
            tuple(cycles.is_property_set(key) for key in _CPUVIEW_FIELDS0410))


def _cpuview_read0410(scene):
    import json
    if _CPUVIEW_KEY0410 not in scene:
        return None
    try:
        raw = scene[_CPUVIEW_KEY0410]
        if type(raw) is not str or len(raw) > 512:
            raise ValueError()
        tag, mode, values, present = json.loads(raw)
        if (tag != "cycles.viewport.v1" or mode not in ('BALANCED', 'FAST') or
                type(values) is not list or type(present) is not list or
                tuple(map(type, values)) != (int, bool, float, int, bool) or
                len(present) != 5 or not all(type(item) is bool for item in present) or
                not 0 <= values[0] <= 1 << 24 or not 0.0 <= values[2] <= 1.0 or
                not 0 <= values[3] <= 4096):
            raise ValueError()
        return mode, (tuple(values), tuple(present))
    except (ValueError, TypeError, RecursionError):
        raise ValueError("视口预设记录无法识别，已保留原设置") from None


def _cpuview_animated0410(scene):
    data = scene.animation_data
    if not data:
        return False
    paths = {scene.cycles.path_from_id(name) for name in _CPUVIEW_FIELDS0410}
    if any(curve.data_path in paths for curve in data.drivers):
        return True
    actions = {data.action} if data.action else set()
    strips = [strip for track in data.nla_tracks for strip in track.strips]
    while strips:
        strip = strips.pop()
        if strip.action:
            actions.add(strip.action)
        if strip.type == 'META':
            strips.extend(strip.strips)
    for action in actions:
        if action.is_empty:
            continue
        if not action.is_action_layered:
            return True
        for layer in action.layers:
            for strip in layer.strips:
                if strip.type != 'KEYFRAME':
                    return True
                for bag in strip.channelbags:
                    if any(curve.data_path in paths for curve in bag.fcurves):
                        return True
    return data.use_tweak_mode


def _cpuview_set0410(cycles, name, value, present):
    # RNA_property_unset alone removes storage without sending an update.
    # Assign the original value first so a running viewport gets the RNA notification.
    setattr(cycles, name, value)
    if not present:
        cycles.property_unset(name)


class _CPUViewRestoreError0410(Exception):
    pass


def _cpuview_apply0410(context, mode):
    import json
    scene = context.scene
    if (not scene or not scene.is_editable or scene.is_evaluated or scene.library or
            scene.override_library or (context.window and context.window.scene != scene)):
        raise ValueError("请选择可编辑的当前本地场景")
    if bpy.app.is_job_running('RENDER'):
        raise ValueError("请等待当前渲染完成")
    old = _cpuview_read0410(scene)
    if mode == 'KEEP':
        if not old:
            raise ValueError("没有待移除的预设记录")
        del scene[_CPUVIEW_KEY0410]
        return "已保留当前视口设置并移除还原记录"
    if mode not in {'BALANCED', 'FAST', 'RESTORE'}:
        raise ValueError("未知的视口预设")
    if not old and mode == 'RESTORE':
        raise ValueError("没有可还原的视口预设")
    if not hasattr(scene, 'cycles'):
        raise ValueError("当前环境未加载 Cycles")
    cycles = scene.cycles
    if mode != 'RESTORE' and (scene.render.engine != 'CYCLES' or cycles.device != 'CPU'):
        raise ValueError("请先在渲染属性中选择 Cycles 和 CPU")
    if _cpuview_animated0410(scene):
        raise ValueError("采样设置受动画或驱动控制，请在原通道中调整")
    if any(cycles.is_property_readonly(k) for k in _CPUVIEW_FIELDS0410):
        raise ValueError("视口采样参数只读")
    before = _cpuview_status0410(cycles)
    all_set = (True,) * len(_CPUVIEW_FIELDS0410)
    if old and before != (_cpuview_target0410(old[0]), all_set):
        raise ValueError("预设已被修改，请先选择“保留当前设置并移除记录”")
    original = old[1] if old else before
    if mode == 'RESTORE':
        desired, after = original, None
        message = "已还原原有视口采样设置"
    else:
        desired = (_cpuview_target0410(mode), all_set)
        if 0 < before[0][0] < 64:
            raise ValueError("当前采样上限低于 64，已保留较低上限")
        if before[0] == desired[0]:
            raise ValueError("当前视口采样已匹配此预设")
        after = json.dumps(["cycles.viewport.v1", mode, *original], allow_nan=False)
        message = "视口最多 64 次采样，已关闭视口降噪，最终渲染设置不变"
    backup = scene.get(_CPUVIEW_KEY0410)
    try:
        for name, value, present in zip(_CPUVIEW_FIELDS0410, *desired):
            _cpuview_set0410(cycles, name, value, present)
        if _cpuview_status0410(cycles) != desired:
            raise ValueError()
        if after is None:
            del scene[_CPUVIEW_KEY0410]
        else:
            scene[_CPUVIEW_KEY0410] = after
        if scene.get(_CPUVIEW_KEY0410) != after:
            raise ValueError()
    except Exception as error:
        failed = False
        for name, value, present in zip(_CPUVIEW_FIELDS0410, *before):
            try:
                setattr(cycles, name, value)
                if not present:
                    cycles.property_unset(name)
            except Exception:
                failed = True
        try:
            if backup is not None:
                scene[_CPUVIEW_KEY0410] = backup
            elif _CPUVIEW_KEY0410 in scene:
                del scene[_CPUVIEW_KEY0410]
            failed |= _cpuview_status0410(cycles) != before or scene.get(_CPUVIEW_KEY0410) != backup
        except Exception:
            failed = True
        if failed:
            raise _CPUViewRestoreError0410("恢复视口采样设置失败，请立即撤销") from error
        raise ValueError("视口采样更新未完成，已恢复原值") from error
    return message


class SCENE_OT_jinzhao_cycles_preview0410(bpy.types.Operator):
    bl_idname = "scene.jinzhao_cycles_preview0410"
    bl_label = "Cycles CPU 视口采样"
    bl_description = "只调整 Cycles 渲染视图中的采样与降噪，保留最终渲染、线程和设备设置"
    bl_options = {'REGISTER', 'UNDO'}

    mode: bpy.props.EnumProperty(name="预设", items=(
        ('BALANCED', "均衡", "自适应采样，最少 16，最多 64，阈值 0.1，关闭视口降噪"),
        ('FAST', "快速", "自适应采样，最少 8，最多 64，阈值 0.1，关闭视口降噪，可能增加噪点"),
        ('RESTORE', "还原", "恢复启用预设前的五项视口设置"),
        ('KEEP', "保留当前设置", "只移除还原记录，保留手动修改")), default='BALANCED')

    def execute(self, context):
        try:
            message = _cpuview_apply0410(context, self.mode)
        except _CPUViewRestoreError0410 as error:
            self.report({'ERROR'}, str(error))
            return {'FINISHED'}
        except Exception as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, message)
        return {'FINISHED'}


class OHOS_MT_cpuview0410(bpy.types.Menu):
    bl_idname = "OHOS_MT_cpuview0410"
    bl_label = "Cycles CPU 视口采样"

    def draw(self, context):
        scene = context.scene
        layout = self.layout
        cmd = "scene.jinzhao_cycles_preview0410"
        cycles = getattr(scene, 'cycles', None)
        if cycles and scene.render.engine == 'CYCLES' and cycles.device == 'CPU':
            layout.label(text="仅视口 · 上限 64 · 关闭视口降噪")
            layout.operator(cmd, text="均衡 · 最小采样 16").mode = 'BALANCED'
            layout.operator(cmd, text="快速 · 最小采样 8").mode = 'FAST'
        else:
            layout.label(text="请先选择 Cycles 和 CPU")
        if _CPUVIEW_KEY0410 in scene:
            layout.separator()
            layout.operator(cmd, text="还原原有视口设置").mode = 'RESTORE'
            layout.operator(cmd, text="保留当前设置并移除记录").mode = 'KEEP'


def _cpuview_menu0410(layout, context):
    scene = context.scene
    if scene and (scene.render.engine == 'CYCLES' or _CPUVIEW_KEY0410 in scene):
        layout.menu("OHOS_MT_cpuview0410")


def menu(self,context):
    _cpuview_menu0410(self.layout, context)
    self.layout.operator('scene.jinzhao_camera046', text='自动取景', icon='CAMERA_DATA')
    self.layout.menu('OHOS_MT_passes046', text='视图层与通道')
    self.layout.operator('scene.jinzhao_composite046', text='合成曝光')
    self.layout.operator('scene.jinzhao_restore_composite046', text='恢复原合成设置')
    self.layout.separator()
    self.layout.operator('scene.jinzhao_three_point045', text='三点布光', icon='LIGHT_AREA')
    _env045_menu(self,context)
    self.layout.separator()
    self.layout.operator('ohos.dual_output046', text='保存 PNG 预览与线性 EXR')
    self.layout.operator(OHOS_OT_render_copy.bl_idname, icon='IMAGE_DATA')
    self.layout.operator(OHOS_OT_render_copy_omit_path.bl_idname, icon='IMAGE_DATA')


_render_classes045 = (SCENE_OT_jinzhao_cycles_preview0410, OHOS_MT_cpuview0410,
                      SCENE_OT_jinzhao_camera046, SCENE_OT_jinzhao_passes046, OHOS_MT_passes046,
                      SCENE_OT_jinzhao_composite046, SCENE_OT_jinzhao_restore_composite046,
                      OHOS_OT_dual_output046, SCENE_OT_jinzhao_three_point045, OHOS_OT_render_copy, OHOS_OT_render_copy_omit_path)
_registered045 = []


def register():
    if _registered045:
        return
    _env045_register()
    try:
        for cls in _render_classes045:
            bpy.utils.register_class(cls)
            _registered045.append(cls)
        bpy.types.TOPBAR_MT_render.append(menu)
    except Exception:
        while _registered045:
            bpy.utils.unregister_class(_registered045.pop())
        _env045_unregister()
        raise


def unregister():
    if _registered045:
        bpy.types.TOPBAR_MT_render.remove(menu)
        while _registered045:
            bpy.utils.unregister_class(_registered045.pop())
        _env045_unregister()
