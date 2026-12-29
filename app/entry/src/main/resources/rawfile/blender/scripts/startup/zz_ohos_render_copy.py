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
        x,y,xmax,ymax = struct.unpack('<4i',header[b'dataWindow'])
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


def menu(self,context):
    self.layout.separator()
    self.layout.operator(OHOS_OT_render_copy.bl_idname, icon='IMAGE_DATA')
    self.layout.operator(OHOS_OT_render_copy_omit_path.bl_idname, icon='IMAGE_DATA')


def register():
    bpy.utils.register_class(OHOS_OT_render_copy)
    bpy.utils.register_class(OHOS_OT_render_copy_omit_path)
    bpy.types.TOPBAR_MT_render.append(menu)


def unregister():
    bpy.types.TOPBAR_MT_render.remove(menu)
    bpy.utils.unregister_class(OHOS_OT_render_copy_omit_path)
    bpy.utils.unregister_class(OHOS_OT_render_copy)
