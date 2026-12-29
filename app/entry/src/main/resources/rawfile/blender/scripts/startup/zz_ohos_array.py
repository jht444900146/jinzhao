# SPDX-License-Identifier: GPL-3.0-or-later
"""Native linear array for Blender 4.5+. Importing this module changes no scene."""
import bpy


def make_array_group():
    group = bpy.data.node_groups.new("Jinzhao Linear Array", "GeometryNodeTree")
    group.is_modifier = True
    try:
        interface = group.interface
        interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        count = interface.new_socket(name="Count", in_out="INPUT", socket_type="NodeSocketInt")
        count.min_value, count.max_value, count.default_value = 1, 10000, 3
        step = interface.new_socket(name="Step", in_out="INPUT", socket_type="NodeSocketVector")
        step.default_value = (2.5, 0.0, 0.0)
        real = interface.new_socket(name="Realize", in_out="INPUT", socket_type="NodeSocketBool")
        real.default_value = False
        interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

        def node(kind, x, y):
            item = group.nodes.new(kind)
            item.location = (x, y)
            return item

        inputs = node("NodeGroupInput", -700, 60)
        line = node("GeometryNodeMeshLine", -480, 300)
        line.mode = "OFFSET"
        copies = node("GeometryNodeInstanceOnPoints", -240, 260)
        realize = node("GeometryNodeRealizeInstances", 0, -120)
        switch = node("GeometryNodeSwitch", 260, 100)
        switch.input_type = "GEOMETRY"
        outputs = node("NodeGroupOutput", 500, 100)

        wire = group.links.new
        wire(inputs.outputs["Count"], line.inputs["Count"])
        wire(inputs.outputs["Step"], line.inputs["Offset"])
        wire(line.outputs["Mesh"], copies.inputs["Points"])
        wire(inputs.outputs["Geometry"], copies.inputs["Instance"])
        wire(copies.outputs["Instances"], realize.inputs["Geometry"])
        wire(inputs.outputs["Realize"], switch.inputs["Switch"])
        wire(copies.outputs["Instances"], switch.inputs["False"])
        wire(realize.outputs["Geometry"], switch.inputs["True"])
        wire(switch.outputs["Output"], outputs.inputs["Geometry"])
        return group
    except Exception:
        bpy.data.node_groups.remove(group)
        raise


def attach_array(obj, group=None):
    if obj.type != "MESH" or obj.mode != "OBJECT" or not obj.is_editable:
        raise ValueError("Select an editable mesh in Object Mode")
    own_group = group is None
    if own_group:
        group = make_array_group()
    modifier = None
    try:
        modifier = obj.modifiers.new(name="Jinzhao Linear Array", type="NODES")
        modifier.node_group = group
        return modifier
    except Exception:
        if modifier is not None:
            obj.modifiers.remove(modifier)
        if own_group:
            bpy.data.node_groups.remove(group)
        raise


class OBJECT_OT_jinzhao_linear_array(bpy.types.Operator):
    bl_idname = "object.jinzhao_linear_array"
    bl_label = "Jinzhao Linear Array"
    bl_description = "Add editable Geometry Nodes instances along a local offset"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj and obj.type == "MESH" and obj.mode == "OBJECT" and obj.is_editable

    def execute(self, context):
        attach_array(context.active_object)
        return {"FINISHED"}


# Editable geometry nodes for local Z-axis radial and helical distribution.
import math


def _radial_group():
    tree = bpy.data.node_groups.new("今朝3D · 环形阵列", "GeometryNodeTree")
    try:
        tree.is_modifier = True
        def socket(name, kind, default=None, style=None, lo=None, hi=None, direction="INPUT"):
            s = tree.interface.new_socket(name=name, in_out=direction, socket_type="NodeSocket" + kind)
            if style is not None:
                s.subtype = style
            if lo is not None:
                s.min_value = lo
            if hi is not None:
                s.max_value = hi
            if default is not None:
                s.default_value = default
            return s

        socket("Geometry", "Geometry")
        socket("数量", "Int", 8, lo=1, hi=10000)
        socket("半径", "Float", 4.0, "DISTANCE", lo=0.0)
        socket("起始角", "Float", 0.0, "ANGLE")
        socket("圈数", "Float", 1.0).description = "一圈时均匀分布，负值反向，半圈填 0.5"
        socket("每步升高", "Float", 0.0, "DISTANCE").description = "沿物体局部 Z 轴逐个移动的距离"
        socket("跟随旋转", "Bool", True)
        socket("实现实例", "Bool", True).description = "应用修改器或继续编辑网格时请保持开启"
        socket("Geometry", "Geometry", direction="OUTPUT")

        def node(kind, x, y, title=""):
            n = tree.nodes.new(kind)
            n.location = (x, y)
            n.label = title
            return n

        wire = tree.links.new
        def calc(op, x, y, label, a, b=None):
            n = node("ShaderNodeMath", x, y, label)
            n.operation = op
            wire(a, n.inputs[0])
            if isinstance(b, float):
                n.inputs[1].default_value = b
            elif b is not None:
                wire(b, n.inputs[1])
            return n.outputs[0]

        source = node("NodeGroupInput", -1500, 240).outputs
        index = node("GeometryNodeInputIndex", -1480, 530).outputs["Index"]
        line = node("GeometryNodeMeshLine", -580, 690, "分布点")
        line.mode = "OFFSET"
        wire(source["数量"], line.inputs["Count"])
        fraction = calc("DIVIDE", -1260, 450, "序号 / 数量", index, source["数量"])
        turns = calc("MULTIPLY", -1260, 180, "总角度", source["圈数"], math.tau)
        delta = calc("MULTIPLY", -1050, 400, "相对角度", fraction, turns)
        angle = calc("ADD", -840, 350, "角度", delta, source["起始角"])
        cosine = calc("COSINE", -610, 320, "余弦", angle)
        sine = calc("SINE", -610, 70, "正弦", angle)
        x = calc("MULTIPLY", -400, 320, "横向", cosine, source["半径"])
        y = calc("MULTIPLY", -400, 60, "纵向", sine, source["半径"])
        z = calc("MULTIPLY", -400, -200, "高度", index, source["每步升高"])
        xyz = node("ShaderNodeCombineXYZ", -170, 200, "局部位置")
        for i, value in enumerate((x, y, z)):
            wire(value, xyz.inputs[i])
        pos = node("GeometryNodeSetPosition", 60, 530)
        wire(line.outputs["Mesh"], pos.inputs["Geometry"])
        wire(xyz.outputs[0], pos.inputs["Position"])

        turn = node("GeometryNodeSwitch", -160, -270, "转向")
        turn.input_type = "FLOAT"
        turn.inputs["False"].default_value = 0.0
        wire(source["跟随旋转"], turn.inputs["Switch"])
        wire(angle, turn.inputs["True"])
        euler = node("ShaderNodeCombineXYZ", 50, -230, "绕 Z 轴")
        wire(turn.outputs["Output"], euler.inputs["Z"])
        rot = node("FunctionNodeEulerToRotation", 260, -190)
        wire(euler.outputs["Vector"], rot.inputs["Euler"])
        inst = node("GeometryNodeInstanceOnPoints", 490, 420)
        wire(pos.outputs["Geometry"], inst.inputs["Points"])
        wire(source["Geometry"], inst.inputs["Instance"])
        wire(rot.outputs["Rotation"], inst.inputs["Rotation"])
        mesh = node("GeometryNodeRealizeInstances", 750, 10)
        wire(inst.outputs["Instances"], mesh.inputs["Geometry"])
        choose = node("GeometryNodeSwitch", 990, 320)
        choose.input_type = "GEOMETRY"
        wire(source["实现实例"], choose.inputs["Switch"])
        wire(inst.outputs["Instances"], choose.inputs["False"])
        wire(mesh.outputs["Geometry"], choose.inputs["True"])
        output = node("NodeGroupOutput", 1220, 310)
        wire(choose.outputs["Output"], output.inputs["Geometry"])
        return tree
    except Exception:
        bpy.data.node_groups.remove(tree)
        raise


def _attach_radial(obj, values):
    tree = _radial_group()
    mod = None
    try:
        mod = obj.modifiers.new(name="今朝3D · 环形阵列", type="NODES")
        mod.node_group = tree
        for key, value in values.items():
            mod[tree.interface.items_tree[key].identifier] = value
        obj.update_tag()
        return mod
    except Exception:
        if mod is not None:
            obj.modifiers.remove(mod)
        bpy.data.node_groups.remove(tree)
        raise


class OBJECT_OT_jinzhao_radial_array(bpy.types.Operator):
    bl_idname = "object.jinzhao_radial_array"
    bl_label = "今朝3D · 环形阵列"
    bl_description = "绕物体局部 Z 轴分布副本，在几何节点修改器中调整阵列和螺旋"
    bl_options = {"REGISTER", "UNDO"}

    count: bpy.props.IntProperty(name="数量", default=8, min=1, max=10000, soft_max=128)
    radius: bpy.props.FloatProperty(name="半径", default=4.0, min=0.0, subtype="DISTANCE")
    start: bpy.props.FloatProperty(name="起始角", default=0.0, subtype="ANGLE")
    turns: bpy.props.FloatProperty(name="圈数", default=1.0, soft_min=-8.0, soft_max=8.0)
    rise: bpy.props.FloatProperty(name="每步升高", default=0.0, subtype="DISTANCE")
    rotate: bpy.props.BoolProperty(name="跟随旋转", default=True)
    realize: bpy.props.BoolProperty(name="实现实例", default=True, description="应用修改器前请保持开启")

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        if not obj or obj.type != "MESH" or obj.mode != "OBJECT" or not obj.is_editable:
            return False
        if not obj.select_get():
            return False
        if getattr(context.space_data, "type", "") == "VIEW_3D":
            return obj.visible_get(viewport=context.space_data)
        return obj.visible_get()

    def execute(self, context):
        try:
            _attach_radial(context.active_object, {
                "数量": self.count, "半径": self.radius, "起始角": self.start,
                "圈数": self.turns, "每步升高": self.rise,
                "跟随旋转": self.rotate, "实现实例": self.realize,
            })
        except (RuntimeError, TypeError, ValueError, KeyError, AttributeError) as exc:
            self.report({"ERROR"}, "无法创建环形阵列 " + str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


def menu(self, context):
    self.layout.operator(OBJECT_OT_jinzhao_linear_array.bl_idname)
    self.layout.operator(OBJECT_OT_jinzhao_radial_array.bl_idname)


_registered = []


def register():
    if _registered:
        return
    try:
        for cls in (OBJECT_OT_jinzhao_linear_array, OBJECT_OT_jinzhao_radial_array):
            bpy.utils.register_class(cls)
            _registered.append(cls)
        bpy.types.VIEW3D_MT_object.append(menu)
    except Exception:
        while _registered:
            bpy.utils.unregister_class(_registered.pop())
        raise


def unregister():
    if _registered:
        bpy.types.VIEW3D_MT_object.remove(menu)
    while _registered:
        bpy.utils.unregister_class(_registered.pop())
