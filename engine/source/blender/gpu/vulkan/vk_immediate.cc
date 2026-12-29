/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 *
 * Mimics old style OpenGL immediate mode drawing.
 */

#include "GPU_capabilities.hh"
#include "GPU_matrix.hh"

#include "vk_backend.hh"
#include "vk_context.hh"
#include "vk_framebuffer.hh"
#include "vk_immediate.hh"
#include "vk_state_manager.hh"

#include "CLG_log.h"

namespace blender::gpu {

static CLG_LogRef LOG = {"gpu.vulkan"};

uchar *VKImmediate::begin()
{
  /* The generic size helper multiplies as uint. Count the closing vertex in
   * the target's size_t before multiplying by the packed vertex stride. */
  static_assert(sizeof(size_t) >= 8);
  BLI_assert(vertex_format.packed && vertex_format.stride);
  const size_t count = size_t(vertex_len) + (prim_type == GPU_PRIM_LINE_LOOP ? 1 : 0);
  const size_t bytes_needed = size_t(vertex_format.stride) * count;
  const size_t offset_alignment = max_ulul(4, GPU_storage_buffer_alignment());
  VKBuffer &buffer = ensure_space(bytes_needed, offset_alignment);
  if (!buffer.is_mapped()) {
    CLOG_ERROR(&LOG, "Immediate buffer unavailable, skipping this draw.");
    active_buffer_.reset();
    failed_vertices_.reset(new uchar[bytes_needed]);
    return failed_vertices_.get();
  }
  return static_cast<uchar *>(buffer.mapped_memory_get()) + buffer_offset_;
}

void VKImmediate::end()
{
  BLI_assert_msg(prim_type != GPU_PRIM_NONE, "Illegal state: not between an immBegin/End pair.");
  if (failed_vertices_) {
    failed_vertices_.reset();
    return;
  }
  if (vertex_idx == 0 || vertex_idx > vertex_len) {
    return;
  }

  const size_t stride = vertex_format.stride;
  if (prim_type == GPU_PRIM_LINE_LOOP) {
    if (vertex_idx == UINT32_MAX) {
      return;
    }
    uchar *first = static_cast<uchar *>(active_buffer_->mapped_memory_get()) + buffer_offset_;
    /* immBeginAtMost reserves more than it emits. Close at the actual end. */
    memcpy(first + stride * vertex_idx, first, stride);
    prim_type = GPU_PRIM_LINE_STRIP;
    vertex_idx += 1;
  }

  const size_t written = stride * vertex_idx;
  if (!active_buffer_->host_coherent() &&
      !active_buffer_->publish_host_range(buffer_offset_, written))
  {
    active_buffer_.reset();
    buffer_offset_ = 0;
    return;
  }

  VKContext &context = *VKContext::get();
  BLI_assert(context.shader == unwrap(shader));
  Shader &shader = *unwrap(this->shader);
  if (shader.is_polyline) {
    VKBuffer &buffer = active_buffer_.value();
    VKStateManager &state_manager = context.state_manager_get();
    state_manager.storage_buffer_bind(BindSpaceStorageBuffers::Type::Buffer,
                                      &buffer,
                                      GPU_SSBO_POLYLINE_POS_BUF_SLOT,
                                      buffer_offset_);
    state_manager.storage_buffer_bind(BindSpaceStorageBuffers::Type::Buffer,
                                      &buffer,
                                      GPU_SSBO_POLYLINE_COL_BUF_SLOT,
                                      buffer_offset_);
    /* Not used. Satisfy the binding. */
    state_manager.storage_buffer_bind(
        BindSpaceStorageBuffers::Type::Buffer, &buffer, GPU_SSBO_INDEX_BUF_SLOT, buffer_offset_);
    this->polyline_draw_workaround(0);
  }
  else {
    GPU_matrix_bind(wrap(context.shader));
    render_graph::VKResourceAccessInfo &resource_access_info = context.reset_and_get_access_info();
    vertex_attributes_.update_bindings(*this);
    context.active_framebuffer_get()->rendering_ensure(context);

    render_graph::VKDrawNode::CreateInfo draw(resource_access_info);
    draw.node_data.vertex_count = vertex_idx;
    draw.node_data.instance_count = 1;
    draw.node_data.first_vertex = 0;
    draw.node_data.first_instance = 0;

    context.active_framebuffer_get()->vk_viewports_append(draw.node_data.viewport_data.viewports);
    context.active_framebuffer_get()->vk_render_areas_append(
        draw.node_data.viewport_data.scissors);

    vertex_attributes_.bind(draw.node_data.vertex_buffers);
    context.update_pipeline_data(prim_type, vertex_attributes_, draw.node_data.pipeline_data);

    if (draw.node_data.pipeline_data.vk_pipeline != VK_NULL_HANDLE) {
      context.render_graph().add_node(draw);
    }
  }

  buffer_offset_ += written;
}

VKBufferWithOffset VKImmediate::active_buffer() const
{
  VKBufferWithOffset result = {active_buffer_->vk_handle(), buffer_offset_};
  return result;
}

VkDeviceSize VKImmediate::buffer_bytes_free()
{
  return active_buffer_->size_in_bytes() - buffer_offset_;
}

static VkDeviceSize new_buffer_size(VkDeviceSize sub_buffer_size)
{
  return max_ulul(sub_buffer_size, DEFAULT_INTERNAL_BUFFER_SIZE);
}

VKBuffer &VKImmediate::ensure_space(VkDeviceSize bytes_needed, VkDeviceSize offset_alignment)
{
  /* Avoid two live batches sharing a non-coherent atom. A VMA buffer
   * allocation is atom aligned on non-coherent host-visible memory.
   * Coherent memory only needs the vertex and storage offset alignment. */
  if (active_buffer_) {
    if (!active_buffer_->host_coherent()) {
      const VkPhysicalDeviceLimits &limits =
          VKBackend::get().device.physical_device_properties_get().limits;
      offset_alignment = max_ulul(offset_alignment, limits.nonCoherentAtomSize);
    }
    BLI_assert(offset_alignment && !(offset_alignment & (offset_alignment - 1)));
    const VkDeviceSize padding = (VkDeviceSize(0) - buffer_offset_) & (offset_alignment - 1);
    const VkDeviceSize remaining = buffer_bytes_free();
    if (padding <= remaining && bytes_needed <= remaining - padding) {
      buffer_offset_ += padding;
      return active_buffer_.value();
    }
  }

  /* Offset alignment isn't needed when creating buffers as it is managed by VMA. */
  VkDeviceSize alloc_size = new_buffer_size(bytes_needed);
  CLOG_INFO(&LOG,
            3,
            "Immediate buffer cannot hold another %d bytes, it contains %d bytes. A new "
            "buffer will be allocated (size=%d)",
            int(bytes_needed),
            int(buffer_offset_),
            int(alloc_size));
  buffer_offset_ = 0;
  VKBuffer &result = active_buffer_.emplace();
  /* The immediate writer can inherit attributes from the previous vertex,
   * and a line loop reads the first vertex back. Both require CPU reads. */
  result.create(alloc_size,
                VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | VK_BUFFER_USAGE_VERTEX_BUFFER_BIT |
                    VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT,
                VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
                VMA_ALLOCATION_CREATE_MAPPED_BIT |
                    VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT,
                0.8);
  if (result.is_allocated()) {
    debug::object_label(result.vk_handle(), "Immediate");
  }

  return result;
}

}  // namespace blender::gpu
