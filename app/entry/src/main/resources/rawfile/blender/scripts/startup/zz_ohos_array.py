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


def menu(self, context):
    self.layout.operator(OBJECT_OT_jinzhao_linear_array.bl_idname)


def register():
    bpy.utils.register_class(OBJECT_OT_jinzhao_linear_array)
    bpy.types.VIEW3D_MT_object.append(menu)


def unregister():
    bpy.types.VIEW3D_MT_object.remove(menu)
    bpy.utils.unregister_class(OBJECT_OT_jinzhao_linear_array)
