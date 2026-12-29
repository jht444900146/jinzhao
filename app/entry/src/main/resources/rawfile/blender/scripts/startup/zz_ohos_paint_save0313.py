# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep the dirty-image guard for project copies and opening another workspace."""
import bpy

_registered = False


def pending():
    return [im for im in bpy.data.images
            if im.is_dirty and im.type not in {'RENDER_RESULT', 'COMPOSITING'}]


def check_clean(opening=False):
    if pending():
        raise ValueError('纹理尚未保存，请先在图像编辑器中另存为外部图像。')


def _header(self, context):
    if context.region.alignment == 'RIGHT' and pending():
        row = self.layout.row()
        row.alert = True
        row.label(text="纹理未保存，请先另存图像", icon='ERROR')


def _warning(self, context):
    if pending():
        row = self.layout.row()
        row.alert = True
        row.label(text="请先在图像编辑器中另存为外部图像", icon='ERROR')
        self.layout.separator()


def register():
    global _registered
    if not _registered:
        bpy.types.TOPBAR_MT_file.prepend(_warning)
        bpy.types.TOPBAR_HT_upper_bar.prepend(_header)
        _registered = True


def unregister():
    global _registered
    if _registered:
        bpy.types.TOPBAR_HT_upper_bar.remove(_header)
        bpy.types.TOPBAR_MT_file.remove(_warning)
        _registered = False
