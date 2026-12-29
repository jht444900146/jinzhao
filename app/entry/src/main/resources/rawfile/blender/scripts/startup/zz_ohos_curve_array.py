# SPDX-License-Identifier: GPL-3.0-or-later
"""Distribute copies by world-space arc length, preserving local marker scale."""
import bpy


def make_curve_array_group():
    group = bpy.data.node_groups.new("Jinzhao Curve Array", "GeometryNodeTree")
    try:
        group.is_modifier = True
        api = group.interface
        api.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        api.new_socket(name="Path", in_out="INPUT", socket_type="NodeSocketObject")
        count = api.new_socket(name="Count", in_out="INPUT", socket_type="NodeSocketInt")
        count.min_value, count.max_value, count.default_value = 2, 10000, 5
        count.description = "World-space samples per spline. Closed splines omit the duplicate endpoint"
        realize = api.new_socket(name="Realize", in_out="INPUT", socket_type="NodeSocketBool")
        realize.default_value = False
        api.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

        def node(kind, x, y):
            item = group.nodes.new(kind)
            item.location = (x, y)
            return item

        def matrix_node(x, y, label):
            transform = node("GeometryNodeTransform", x, y)
            if hasattr(transform, "mode"):
                transform.mode = "MATRIX"  # 4.5 RNA enum
            else:
                transform.inputs["Mode"].default_value = "Matrix"  # 5.0 menu socket
            transform.label = label
            return transform

        source = node("NodeGroupInput", -1200, 0)
        info = node("GeometryNodeObjectInfo", -965, 380)
        info.transform_space = "ORIGINAL"
        info.inputs["As Instance"].default_value = False
        world = matrix_node(-710, 380, "World-space path")
        sample = node("GeometryNodeCurveToPoints", -470, 380)
        sample.mode = "COUNT"
        self_node = node("GeometryNodeSelfObject", -940, -265)
        carrier = node("GeometryNodeObjectInfo", -710, -265)
        carrier.transform_space = "ORIGINAL"
        inverse = node("FunctionNodeInvertMatrix", -455, -310)
        copies = node("GeometryNodeInstanceOnPoints", -175, 280)
        local = matrix_node(70, 250, "Back to local space")
        real = node("GeometryNodeRealizeInstances", 310, -75)
        switch = node("GeometryNodeSwitch", 545, 260)
        switch.input_type = "GEOMETRY"
        guard = node("GeometryNodeSwitch", 785, 260)
        guard.input_type = "GEOMETRY"
        guard.label = "Valid object transform"
        output = node("NodeGroupOutput", 1030, 260)
        wire = group.links.new
        wire(source.outputs["Path"], info.inputs["Object"])
        wire(info.outputs["Geometry"], world.inputs["Geometry"])
        wire(info.outputs["Transform"], world.inputs["Transform"])
        wire(world.outputs["Geometry"], sample.inputs["Curve"])
        wire(source.outputs["Count"], sample.inputs["Count"])
        # Use only the carrier's transform outputs. Requesting its own evaluated
        # geometry from Object Info would introduce a dependency cycle.
        wire(self_node.outputs["Self Object"], carrier.inputs["Object"])
        wire(carrier.outputs["Transform"], inverse.inputs["Matrix"])
        wire(carrier.outputs["Scale"], copies.inputs["Scale"])
        wire(sample.outputs["Points"], copies.inputs["Points"])
        wire(sample.outputs["Rotation"], copies.inputs["Rotation"])
        wire(source.outputs["Geometry"], copies.inputs["Instance"])
        wire(copies.outputs["Instances"], local.inputs["Geometry"])
        wire(inverse.outputs["Matrix"], local.inputs["Transform"])
        wire(local.outputs["Geometry"], real.inputs["Geometry"])
        wire(local.outputs["Geometry"], switch.inputs["False"])
        wire(real.outputs["Geometry"], switch.inputs["True"])
        wire(source.outputs["Realize"], switch.inputs["Switch"])
        wire(inverse.outputs["Invertible"], guard.inputs["Switch"])
        wire(source.outputs["Geometry"], guard.inputs["False"])
        wire(switch.outputs["Output"], guard.inputs["True"])
        wire(guard.outputs["Output"], output.inputs["Geometry"])
        return group
    except Exception:
        bpy.data.node_groups.remove(group)
        raise


def attach_curve_array(mesh, path):
    if not mesh or mesh.type != "MESH" or mesh.mode != "OBJECT" or not mesh.is_editable:
        raise ValueError("An editable mesh in Object Mode is required")
    if not path or path.type != "CURVE" or not path.data.splines:
        raise ValueError("A curve with a spline is required")
    group = make_curve_array_group()
    modifier = None
    try:
        modifier = mesh.modifiers.new(name="Jinzhao Curve Array", type="NODES")
        modifier.node_group = group
        modifier[group.interface.items_tree["Path"].identifier] = path
        mesh.update_tag()
        return modifier
    except Exception:
        if modifier is not None:
            mesh.modifiers.remove(modifier)
        bpy.data.node_groups.remove(group)
        raise


class OBJECT_OT_jinzhao_curve_array(bpy.types.Operator):
    bl_idname = "object.jinzhao_curve_array"
    bl_label = "Jinzhao Curve Array"
    bl_description = "Select a curve and an active mesh. Copies follow the curve along local +Z"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        if not obj or obj.type != "MESH" or obj.mode != "OBJECT" or not obj.is_editable:
            return False
        selected = context.selected_objects
        return (len(selected) == 2 and obj in selected and
                any(o.type == "CURVE" and o.data.splines for o in selected))

    def execute(self, context):
        path = next(o for o in context.selected_objects if o.type == "CURVE")
        attach_curve_array(context.active_object, path)
        return {"FINISHED"}


def menu(self, context):
    self.layout.operator(OBJECT_OT_jinzhao_curve_array.bl_idname)


def register():
    bpy.utils.register_class(OBJECT_OT_jinzhao_curve_array)
    bpy.types.VIEW3D_MT_object.append(menu)


def unregister():
    bpy.types.VIEW3D_MT_object.remove(menu)
    bpy.utils.unregister_class(OBJECT_OT_jinzhao_curve_array)
