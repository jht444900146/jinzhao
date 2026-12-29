/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */
#include "BKE_appdir.hh"
#include "BKE_blender_version.h"

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"

#include "CLG_log.h"

#include "vk_backend.hh"
#include "vk_pipeline_pool.hh"

#if defined(__OHOS__) && defined(JINZHAO_VK_CACHE_BUILD) && JINZHAO_VK_CACHE_BUILD > 0
#  define JINZHAO_VK_CACHE_ON
#  include "BKE_global.hh"
#  include <cerrno>
#  include <cstdint>
#  include <cstdio>
#  include <cstdlib>
#  include <cstring>
#  include <memory>
#  include <chrono>
#  include <mutex>
#  include <utility>
#  include <fcntl.h>
#  include <sys/file.h>
#  include <sys/stat.h>
#  include <unistd.h>
#  include <zlib.h>
#  include <hilog/log.h>
#  undef LOG_TAG
#  define LOG_TAG "JinzhaoGPU"
#endif

#if defined(WITH_BUILDINFO) && !defined(JINZHAO_VK_CACHE_ON)
extern "C" char build_hash[];
static CLG_LogRef LOG = {"gpu.vulkan"};
#endif

namespace blender::gpu {

#ifdef JINZHAO_VK_CACHE_ON
__attribute__((visibility("hidden"))) VkResult jinzhao_vk_submission_status();
#endif

VKPipelinePool::VKPipelinePool()
{
  /* Initialize VkComputePipelineCreateInfo */
  vk_compute_pipeline_create_info_.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO;
  vk_compute_pipeline_create_info_.pNext = nullptr;
  vk_compute_pipeline_create_info_.flags = 0;
  vk_compute_pipeline_create_info_.layout = VK_NULL_HANDLE;
  vk_compute_pipeline_create_info_.basePipelineHandle = VK_NULL_HANDLE;
  vk_compute_pipeline_create_info_.basePipelineIndex = 0;
  VkPipelineShaderStageCreateInfo &vk_pipeline_shader_stage_create_info =
      vk_compute_pipeline_create_info_.stage;
  vk_pipeline_shader_stage_create_info.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
  vk_pipeline_shader_stage_create_info.pNext = nullptr;
  vk_pipeline_shader_stage_create_info.flags = 0;
  vk_pipeline_shader_stage_create_info.stage = VK_SHADER_STAGE_COMPUTE_BIT;
  vk_pipeline_shader_stage_create_info.module = VK_NULL_HANDLE;
  vk_pipeline_shader_stage_create_info.pName = "main";

  /* Initialize VkGraphicsPipelineCreateInfo */
  vk_graphics_pipeline_create_info_ = {};
  vk_graphics_pipeline_create_info_.sType = VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO;
  vk_graphics_pipeline_create_info_.pNext = &vk_pipeline_rendering_create_info_;
  vk_graphics_pipeline_create_info_.stageCount = 0;
  vk_graphics_pipeline_create_info_.pStages = vk_pipeline_shader_stage_create_info_;
  vk_graphics_pipeline_create_info_.pInputAssemblyState =
      &vk_pipeline_input_assembly_state_create_info_;
  vk_graphics_pipeline_create_info_.pVertexInputState =
      &vk_pipeline_vertex_input_state_create_info_;
  vk_graphics_pipeline_create_info_.pRasterizationState =
      &vk_pipeline_rasterization_state_create_info_;
  vk_graphics_pipeline_create_info_.pDynamicState = &vk_pipeline_dynamic_state_create_info_;
  vk_graphics_pipeline_create_info_.pViewportState = &vk_pipeline_viewport_state_create_info_;
  vk_graphics_pipeline_create_info_.pMultisampleState =
      &vk_pipeline_multisample_state_create_info_;
  vk_graphics_pipeline_create_info_.pColorBlendState = &vk_pipeline_color_blend_state_create_info_;

  /* Initialize VkPipelineRenderingCreateInfo */
  vk_pipeline_rendering_create_info_ = {};
  vk_pipeline_rendering_create_info_.sType = VK_STRUCTURE_TYPE_PIPELINE_RENDERING_CREATE_INFO;

  /* Initialize VkPipelineShaderStageCreateInfo */
  for (int i : IndexRange(3)) {
    vk_pipeline_shader_stage_create_info_[i].sType =
        VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    vk_pipeline_shader_stage_create_info_[i].pNext = nullptr;
    vk_pipeline_shader_stage_create_info_[i].flags = 0;
    vk_pipeline_shader_stage_create_info_[i].module = VK_NULL_HANDLE;
    vk_pipeline_shader_stage_create_info_[i].pName = "main";
  }
  vk_pipeline_shader_stage_create_info_[0].stage = VK_SHADER_STAGE_VERTEX_BIT;
  vk_pipeline_shader_stage_create_info_[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT;
  vk_pipeline_shader_stage_create_info_[2].stage = VK_SHADER_STAGE_GEOMETRY_BIT;

  /* Initialize VkPipelineInputAssemblyStateCreateInfo */
  vk_pipeline_input_assembly_state_create_info_ = {};
  vk_pipeline_input_assembly_state_create_info_.sType =
      VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO;

  /* Initialize VkPipelineVertexInputStateCreateInfo */
  vk_pipeline_vertex_input_state_create_info_ = {};
  vk_pipeline_vertex_input_state_create_info_.sType =
      VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO;

  /* Initialize VkPipelineRasterizationStateCreateInfo */
  vk_pipeline_rasterization_state_create_info_ = {};
  vk_pipeline_rasterization_state_create_info_.sType =
      VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO;
  vk_pipeline_rasterization_state_create_info_.lineWidth = 1.0f;
  vk_pipeline_rasterization_state_create_info_.frontFace = VK_FRONT_FACE_CLOCKWISE;
  vk_pipeline_rasterization_state_create_info_.pNext =
      &vk_pipeline_rasterization_provoking_vertex_state_info_;

  vk_pipeline_rasterization_provoking_vertex_state_info_ = {};
  vk_pipeline_rasterization_provoking_vertex_state_info_.sType =
      VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_PROVOKING_VERTEX_STATE_CREATE_INFO_EXT;
  vk_pipeline_rasterization_provoking_vertex_state_info_.provokingVertexMode =
      VK_PROVOKING_VERTEX_MODE_LAST_VERTEX_EXT;

  vk_dynamic_states_ = {VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR};
  vk_pipeline_dynamic_state_create_info_ = {};
  vk_pipeline_dynamic_state_create_info_.sType =
      VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO;

  vk_pipeline_viewport_state_create_info_ = {};
  vk_pipeline_viewport_state_create_info_.sType =
      VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO;

  /* Initialize VkPipelineMultisampleStateCreateInfo */
  vk_pipeline_multisample_state_create_info_ = {};
  vk_pipeline_multisample_state_create_info_.sType =
      VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO;
  vk_pipeline_multisample_state_create_info_.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;
  vk_pipeline_multisample_state_create_info_.minSampleShading = 1.0f;

  /* Initialize VkPipelineColorBlendStateCreateInfo */
  vk_pipeline_color_blend_state_create_info_ = {};
  vk_pipeline_color_blend_state_create_info_.sType =
      VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO;
  vk_pipeline_color_blend_attachment_state_template_.colorWriteMask = VK_COLOR_COMPONENT_R_BIT |
                                                                      VK_COLOR_COMPONENT_G_BIT |
                                                                      VK_COLOR_COMPONENT_B_BIT |
                                                                      VK_COLOR_COMPONENT_A_BIT;
  /* Initialize VkPipelineDepthStencilStateCreateInfo */
  vk_pipeline_depth_stencil_state_create_info_ = {};
  vk_pipeline_depth_stencil_state_create_info_.sType =
      VK_STRUCTURE_TYPE_PIPELINE_DEPTH_STENCIL_STATE_CREATE_INFO;

  /* Initialize VkSpecializationInfo. */
  vk_specialization_info_.mapEntryCount = 0;
  vk_specialization_info_.pMapEntries = nullptr;
  vk_specialization_info_.dataSize = 0;
  vk_specialization_info_.pData = nullptr;

  vk_push_constant_range_.stageFlags = 0;
  vk_push_constant_range_.offset = 0;
  vk_push_constant_range_.size = 0;
}
void VKPipelinePool::init()
{
  VKDevice &device = VKBackend::get().device;
  VkPipelineCacheCreateInfo create_info = {};
  create_info.sType = VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO;
#ifdef JINZHAO_VK_CACHE_ON
  auto create_empty = [&](VkPipelineCache &cache, const char *label) {
    if (vkCreatePipelineCache(device.vk_handle(), &create_info, nullptr, &cache) != VK_SUCCESS) {
      cache = VK_NULL_HANDLE;
    }
    else if (cache != VK_NULL_HANDLE) {
      debug::object_label(cache, label);
    }
  };
  create_empty(vk_pipeline_cache_static_, "VkPipelineCache.Static");
  create_empty(vk_pipeline_cache_non_static_, "VkPipelineCache.Dynamic");
#else
  vkCreatePipelineCache(device.vk_handle(), &create_info, nullptr, &vk_pipeline_cache_static_);
  debug::object_label(vk_pipeline_cache_static_, "VkPipelineCache.Static");
  vkCreatePipelineCache(device.vk_handle(), &create_info, nullptr, &vk_pipeline_cache_non_static_);
  debug::object_label(vk_pipeline_cache_non_static_, "VkPipelineCache.Dynamic");
#endif
}

VkSpecializationInfo *VKPipelinePool::specialization_info_update(
    Span<shader::SpecializationConstant::Value> specialization_constants)
{
  if (specialization_constants.is_empty()) {
    return nullptr;
  }

  while (vk_specialization_map_entries_.size() < specialization_constants.size()) {
    uint32_t constant_id = vk_specialization_map_entries_.size();
    VkSpecializationMapEntry vk_specialization_map_entry = {};
    vk_specialization_map_entry.constantID = constant_id;
    vk_specialization_map_entry.offset = constant_id * sizeof(uint32_t);
    vk_specialization_map_entry.size = sizeof(uint32_t);
    vk_specialization_map_entries_.append(vk_specialization_map_entry);
  }
  vk_specialization_info_.dataSize = specialization_constants.size() * sizeof(uint32_t);
  vk_specialization_info_.pData = specialization_constants.data();
  vk_specialization_info_.mapEntryCount = specialization_constants.size();
  vk_specialization_info_.pMapEntries = vk_specialization_map_entries_.data();
  return &vk_specialization_info_;
}

void VKPipelinePool::specialization_info_reset()
{
  vk_specialization_info_.dataSize = 0;
  vk_specialization_info_.pData = nullptr;
  vk_specialization_info_.mapEntryCount = 0;
  vk_specialization_info_.pMapEntries = nullptr;
}

VkPipeline VKPipelinePool::get_or_create_compute_pipeline(VKComputeInfo &compute_info,
                                                          const bool is_static_shader,
                                                          VkPipeline vk_pipeline_base)
{
  std::scoped_lock lock(mutex_);
  const VkPipeline *found_pipeline = compute_pipelines_.lookup_ptr(compute_info);
  if (found_pipeline) {
    VkPipeline result = *found_pipeline;
    BLI_assert(result != VK_NULL_HANDLE);
    return result;
  }
#ifdef JINZHAO_VK_CACHE_ON
  /* Never start another costly compile after submission has stopped. */
  if (jinzhao_vk_submission_status() != VK_SUCCESS) {
    return VK_NULL_HANDLE;
  }
#endif

  vk_compute_pipeline_create_info_.layout = compute_info.vk_pipeline_layout;
  vk_compute_pipeline_create_info_.stage.module = compute_info.vk_shader_module;
  vk_compute_pipeline_create_info_.basePipelineHandle = vk_pipeline_base;
  vk_compute_pipeline_create_info_.stage.pSpecializationInfo = specialization_info_update(
      compute_info.specialization_constants);

  /* Build pipeline. */
  VKBackend &backend = VKBackend::get();
  VKDevice &device = backend.device;
  if (device.extensions_get().descriptor_buffer) {
    vk_compute_pipeline_create_info_.flags |= VK_PIPELINE_CREATE_DESCRIPTOR_BUFFER_BIT_EXT;
  }

  VkPipeline pipeline = VK_NULL_HANDLE;
  const VkResult created = vkCreateComputePipelines(device.vk_handle(),
      is_static_shader ? vk_pipeline_cache_static_ :
                         vk_pipeline_cache_non_static_,
      1,
      &vk_compute_pipeline_create_info_,
      nullptr,
      &pipeline);
  if (created == VK_SUCCESS && pipeline != VK_NULL_HANDLE) {
    compute_pipelines_.add(compute_info, pipeline);
  }
  else {
#ifdef JINZHAO_VK_CACHE_ON
    /* The pool mutex serializes this counter. Do not log names or handles. */
    static unsigned reported = 0;
    if (reported < 4) {
      ++reported;
      OH_LOG_ERROR(LOG_APP, "JZVK57 compute create=%{public}d empty=%{public}d",
                   int(created), int(pipeline == VK_NULL_HANDLE));
    }
#endif
    /* A speculative compile may be retried on demand. Always reset the shared create info. */
    pipeline = VK_NULL_HANDLE;
  }

  /* Reset values to initial value. */
  vk_compute_pipeline_create_info_.flags = 0;
  vk_compute_pipeline_create_info_.layout = VK_NULL_HANDLE;
  vk_compute_pipeline_create_info_.stage.module = VK_NULL_HANDLE;
  vk_compute_pipeline_create_info_.stage.pSpecializationInfo = nullptr;
  vk_compute_pipeline_create_info_.basePipelineHandle = VK_NULL_HANDLE;
  specialization_info_reset();

  return pipeline;
}

VkPipeline VKPipelinePool::get_or_create_graphics_pipeline(VKGraphicsInfo &graphics_info,
                                                           const bool is_static_shader,
                                                           VkPipeline vk_pipeline_base)
{
  std::scoped_lock lock(mutex_);
  graphics_info.fragment_shader.update_hash();
  const VkPipeline *found_pipeline = graphic_pipelines_.lookup_ptr(graphics_info);
  if (found_pipeline) {
    VkPipeline result = *found_pipeline;
    BLI_assert(result != VK_NULL_HANDLE);
    return result;
  }
#ifdef JINZHAO_VK_CACHE_ON
  /* Never start another costly compile after submission has stopped. */
  if (jinzhao_vk_submission_status() != VK_SUCCESS) {
    return VK_NULL_HANDLE;
  }
#endif

  /* Specialization constants */
  VkSpecializationInfo *specialization_info = specialization_info_update(
      graphics_info.specialization_constants);

  /* Shader stages */
  vk_graphics_pipeline_create_info_.stageCount =
      graphics_info.pre_rasterization.vk_geometry_module == VK_NULL_HANDLE ? 2 : 3;
  vk_pipeline_shader_stage_create_info_[0].module =
      graphics_info.pre_rasterization.vk_vertex_module;
  vk_pipeline_shader_stage_create_info_[0].pSpecializationInfo = specialization_info;
  vk_pipeline_shader_stage_create_info_[1].module =
      graphics_info.fragment_shader.vk_fragment_module;
  vk_pipeline_shader_stage_create_info_[1].pSpecializationInfo = specialization_info;
  vk_pipeline_shader_stage_create_info_[2].module =
      graphics_info.pre_rasterization.vk_geometry_module;
  vk_pipeline_shader_stage_create_info_[2].pSpecializationInfo = specialization_info;

  /* Input assembly */
  vk_pipeline_input_assembly_state_create_info_.topology = graphics_info.vertex_in.vk_topology;
  vk_pipeline_input_assembly_state_create_info_.primitiveRestartEnable =
      ELEM(graphics_info.vertex_in.vk_topology,
           VK_PRIMITIVE_TOPOLOGY_POINT_LIST,
           VK_PRIMITIVE_TOPOLOGY_LINE_LIST,
           VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST,
           VK_PRIMITIVE_TOPOLOGY_LINE_LIST_WITH_ADJACENCY) ?
          VK_FALSE :
          VK_TRUE;
  vk_pipeline_vertex_input_state_create_info_.pVertexAttributeDescriptions =
      graphics_info.vertex_in.attributes.data();
  vk_pipeline_vertex_input_state_create_info_.vertexAttributeDescriptionCount =
      graphics_info.vertex_in.attributes.size();
  vk_pipeline_vertex_input_state_create_info_.pVertexBindingDescriptions =
      graphics_info.vertex_in.bindings.data();
  vk_pipeline_vertex_input_state_create_info_.vertexBindingDescriptionCount =
      graphics_info.vertex_in.bindings.size();

  /* Rasterization state */
  vk_pipeline_rasterization_state_create_info_.frontFace = graphics_info.state.invert_facing ?
                                                               VK_FRONT_FACE_COUNTER_CLOCKWISE :
                                                               VK_FRONT_FACE_CLOCKWISE;
  vk_pipeline_rasterization_state_create_info_.cullMode = to_vk_cull_mode_flags(
      static_cast<eGPUFaceCullTest>(graphics_info.state.culling_test));
  if (graphics_info.state.shadow_bias) {
    vk_pipeline_rasterization_state_create_info_.depthBiasEnable = VK_TRUE;
    vk_pipeline_rasterization_state_create_info_.depthBiasSlopeFactor = 2.0f;
    vk_pipeline_rasterization_state_create_info_.depthBiasConstantFactor = 1.0f;
    vk_pipeline_rasterization_state_create_info_.depthBiasClamp = 0.0f;
  }
  else {
    vk_pipeline_rasterization_state_create_info_.depthBiasEnable = VK_FALSE;
  }
  vk_pipeline_rasterization_state_create_info_.frontFace = graphics_info.state.invert_facing ?
                                                               VK_FRONT_FACE_COUNTER_CLOCKWISE :
                                                               VK_FRONT_FACE_CLOCKWISE;
  vk_pipeline_rasterization_provoking_vertex_state_info_.provokingVertexMode =
      graphics_info.state.provoking_vert == GPU_VERTEX_LAST ?
          VK_PROVOKING_VERTEX_MODE_LAST_VERTEX_EXT :
          VK_PROVOKING_VERTEX_MODE_FIRST_VERTEX_EXT;

  /* Dynamic state */
  vk_pipeline_dynamic_state_create_info_.dynamicStateCount = vk_dynamic_states_.size();
  vk_pipeline_dynamic_state_create_info_.pDynamicStates = vk_dynamic_states_.data();

  /* Viewport state */
  vk_pipeline_viewport_state_create_info_.pViewports = nullptr;
  vk_pipeline_viewport_state_create_info_.viewportCount =
      graphics_info.fragment_shader.viewports.size();
  vk_pipeline_viewport_state_create_info_.pScissors = nullptr;
  vk_pipeline_viewport_state_create_info_.scissorCount =
      graphics_info.fragment_shader.scissors.size();

  /* Color blending */
  const VKExtensions &extensions = VKBackend::get().device.extensions_get();
  {
    VkPipelineColorBlendStateCreateInfo &cb = vk_pipeline_color_blend_state_create_info_;
    VkPipelineColorBlendAttachmentState &att_state =
        vk_pipeline_color_blend_attachment_state_template_;

    att_state.blendEnable = VK_TRUE;
    att_state.alphaBlendOp = VK_BLEND_OP_ADD;
    att_state.colorBlendOp = VK_BLEND_OP_ADD;
    att_state.srcColorBlendFactor = VK_BLEND_FACTOR_DST_ALPHA;
    att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ONE;
    att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ZERO;
    att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
    att_state.colorWriteMask = 0;
    cb.blendConstants[0] = 1.0f;
    cb.blendConstants[1] = 1.0f;
    cb.blendConstants[2] = 1.0f;
    cb.blendConstants[3] = 1.0f;

    switch (graphics_info.state.blend) {
      default:
      case GPU_BLEND_ALPHA:
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_SRC_ALPHA;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
        break;

      case GPU_BLEND_ALPHA_PREMULT:
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
        break;

      case GPU_BLEND_ADDITIVE:
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_SRC_ALPHA;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ZERO;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE;
        break;

      case GPU_BLEND_SUBTRACT:
      case GPU_BLEND_ADDITIVE_PREMULT:
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE;
        break;

      case GPU_BLEND_MULTIPLY:
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_DST_COLOR;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ZERO;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_DST_ALPHA;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ZERO;
        break;

      case GPU_BLEND_INVERT:
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_DST_COLOR;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ZERO;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ZERO;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE;
        break;

      case GPU_BLEND_OIT:
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ZERO;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
        break;

      case GPU_BLEND_BACKGROUND:
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_DST_ALPHA;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_SRC_ALPHA;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ZERO;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_SRC_ALPHA;
        break;

      case GPU_BLEND_ALPHA_UNDER_PREMUL:
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_DST_ALPHA;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_DST_ALPHA;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE;
        break;

      case GPU_BLEND_CUSTOM:
#ifdef __OHOS__
        /* Approximate dual-source compositing with premultiplied alpha. */
        if (!VKBackend::get().device.physical_device_features_get().dualSrcBlend) {
          att_state.srcColorBlendFactor = VK_BLEND_FACTOR_ONE;
          att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
          att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ONE;
          att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
          break;
        }
#endif
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_SRC1_COLOR;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ONE;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_SRC1_ALPHA;
        break;

      case GPU_BLEND_OVERLAY_MASK_FROM_ALPHA:
        att_state.srcColorBlendFactor = VK_BLEND_FACTOR_ZERO;
        att_state.dstColorBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
        att_state.srcAlphaBlendFactor = VK_BLEND_FACTOR_ZERO;
        att_state.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
        break;
    }

    if (graphics_info.state.blend == GPU_BLEND_SUBTRACT) {
      att_state.alphaBlendOp = VK_BLEND_OP_REVERSE_SUBTRACT;
      att_state.colorBlendOp = VK_BLEND_OP_REVERSE_SUBTRACT;
    }
    else {
      att_state.alphaBlendOp = VK_BLEND_OP_ADD;
      att_state.colorBlendOp = VK_BLEND_OP_ADD;
    }

    if (graphics_info.state.blend != GPU_BLEND_NONE) {
      att_state.blendEnable = VK_TRUE;
    }
    else {
      att_state.blendEnable = VK_FALSE;
    }

    /* Adjust the template with the color components in the write mask. */
    if ((graphics_info.state.write_mask & GPU_WRITE_RED) != 0) {
      att_state.colorWriteMask |= VK_COLOR_COMPONENT_R_BIT;
    }
    if ((graphics_info.state.write_mask & GPU_WRITE_GREEN) != 0) {
      att_state.colorWriteMask |= VK_COLOR_COMPONENT_G_BIT;
    }
    if ((graphics_info.state.write_mask & GPU_WRITE_BLUE) != 0) {
      att_state.colorWriteMask |= VK_COLOR_COMPONENT_B_BIT;
    }
    if ((graphics_info.state.write_mask & GPU_WRITE_ALPHA) != 0) {
      att_state.colorWriteMask |= VK_COLOR_COMPONENT_A_BIT;
    }

    /* Logic ops. */
    if (graphics_info.state.logic_op_xor && extensions.logic_ops) {
      cb.logicOpEnable = VK_TRUE;
      cb.logicOp = VK_LOGIC_OP_XOR;
    }

    vk_pipeline_color_blend_attachment_states_.clear();
    vk_pipeline_color_blend_attachment_states_.append_n_times(
        vk_pipeline_color_blend_attachment_state_template_,
        graphics_info.fragment_out.color_attachment_size);
    vk_pipeline_color_blend_state_create_info_.attachmentCount =
        vk_pipeline_color_blend_attachment_states_.size();
    vk_pipeline_color_blend_state_create_info_.pAttachments =
        vk_pipeline_color_blend_attachment_states_.data();
  }

  if (graphics_info.fragment_out.depth_attachment_format != VK_FORMAT_UNDEFINED) {
    vk_graphics_pipeline_create_info_.pDepthStencilState =
        &vk_pipeline_depth_stencil_state_create_info_;
    vk_pipeline_depth_stencil_state_create_info_.depthWriteEnable =
        (graphics_info.state.write_mask & GPU_WRITE_DEPTH) ? VK_TRUE : VK_FALSE;

    vk_pipeline_depth_stencil_state_create_info_.depthTestEnable = VK_TRUE;
    switch (graphics_info.state.depth_test) {
      case GPU_DEPTH_LESS:
        vk_pipeline_depth_stencil_state_create_info_.depthCompareOp = VK_COMPARE_OP_LESS;
        break;
      case GPU_DEPTH_LESS_EQUAL:
        vk_pipeline_depth_stencil_state_create_info_.depthCompareOp = VK_COMPARE_OP_LESS_OR_EQUAL;
        break;
      case GPU_DEPTH_EQUAL:
        vk_pipeline_depth_stencil_state_create_info_.depthCompareOp = VK_COMPARE_OP_EQUAL;
        break;
      case GPU_DEPTH_GREATER:
        vk_pipeline_depth_stencil_state_create_info_.depthCompareOp = VK_COMPARE_OP_GREATER;
        break;
      case GPU_DEPTH_GREATER_EQUAL:
        vk_pipeline_depth_stencil_state_create_info_.depthCompareOp =
            VK_COMPARE_OP_GREATER_OR_EQUAL;
        break;
      case GPU_DEPTH_ALWAYS:
        vk_pipeline_depth_stencil_state_create_info_.depthCompareOp = VK_COMPARE_OP_ALWAYS;
        break;
      case GPU_DEPTH_NONE:
        vk_pipeline_depth_stencil_state_create_info_.depthTestEnable = VK_FALSE;
        vk_pipeline_depth_stencil_state_create_info_.depthCompareOp = VK_COMPARE_OP_NEVER;
        break;
    }
  }

  if (graphics_info.fragment_out.stencil_attachment_format != VK_FORMAT_UNDEFINED) {
    vk_graphics_pipeline_create_info_.pDepthStencilState =
        &vk_pipeline_depth_stencil_state_create_info_;

    switch (graphics_info.state.stencil_test) {
      case GPU_STENCIL_NEQUAL:
        vk_pipeline_depth_stencil_state_create_info_.stencilTestEnable = VK_TRUE;
        vk_pipeline_depth_stencil_state_create_info_.front.compareOp = VK_COMPARE_OP_NOT_EQUAL;
        break;
      case GPU_STENCIL_EQUAL:
        vk_pipeline_depth_stencil_state_create_info_.stencilTestEnable = VK_TRUE;
        vk_pipeline_depth_stencil_state_create_info_.front.compareOp = VK_COMPARE_OP_EQUAL;
        break;
      case GPU_STENCIL_ALWAYS:
        vk_pipeline_depth_stencil_state_create_info_.stencilTestEnable = VK_TRUE;
        vk_pipeline_depth_stencil_state_create_info_.front.compareOp = VK_COMPARE_OP_ALWAYS;
        break;
      case GPU_STENCIL_NONE:
        vk_pipeline_depth_stencil_state_create_info_.stencilTestEnable = VK_FALSE;
        vk_pipeline_depth_stencil_state_create_info_.front.compareOp = VK_COMPARE_OP_ALWAYS;
        break;
    }

    vk_pipeline_depth_stencil_state_create_info_.front.compareMask =
        graphics_info.mutable_state.stencil_compare_mask;
    vk_pipeline_depth_stencil_state_create_info_.front.reference =
        graphics_info.mutable_state.stencil_reference;
    vk_pipeline_depth_stencil_state_create_info_.front.writeMask =
        graphics_info.mutable_state.stencil_write_mask;

    switch (graphics_info.state.stencil_op) {
      case GPU_STENCIL_OP_REPLACE:
        vk_pipeline_depth_stencil_state_create_info_.front.failOp = VK_STENCIL_OP_KEEP;
        vk_pipeline_depth_stencil_state_create_info_.front.passOp = VK_STENCIL_OP_REPLACE;
        vk_pipeline_depth_stencil_state_create_info_.front.depthFailOp = VK_STENCIL_OP_KEEP;
        vk_pipeline_depth_stencil_state_create_info_.back =
            vk_pipeline_depth_stencil_state_create_info_.front;
        break;

      case GPU_STENCIL_OP_COUNT_DEPTH_PASS:
        vk_pipeline_depth_stencil_state_create_info_.front.failOp = VK_STENCIL_OP_KEEP;
        vk_pipeline_depth_stencil_state_create_info_.front.passOp =
            VK_STENCIL_OP_DECREMENT_AND_WRAP;
        vk_pipeline_depth_stencil_state_create_info_.front.depthFailOp = VK_STENCIL_OP_KEEP;
        vk_pipeline_depth_stencil_state_create_info_.back =
            vk_pipeline_depth_stencil_state_create_info_.front;
        vk_pipeline_depth_stencil_state_create_info_.back.passOp =
            VK_STENCIL_OP_INCREMENT_AND_WRAP;
        break;

      case GPU_STENCIL_OP_COUNT_DEPTH_FAIL:
        vk_pipeline_depth_stencil_state_create_info_.front.failOp = VK_STENCIL_OP_KEEP;
        vk_pipeline_depth_stencil_state_create_info_.front.passOp = VK_STENCIL_OP_KEEP;
        vk_pipeline_depth_stencil_state_create_info_.front.depthFailOp =
            VK_STENCIL_OP_INCREMENT_AND_WRAP;
        vk_pipeline_depth_stencil_state_create_info_.back =
            vk_pipeline_depth_stencil_state_create_info_.front;
        vk_pipeline_depth_stencil_state_create_info_.back.depthFailOp =
            VK_STENCIL_OP_DECREMENT_AND_WRAP;
        break;

      case GPU_STENCIL_OP_NONE:
      default:
        vk_pipeline_depth_stencil_state_create_info_.front.failOp = VK_STENCIL_OP_KEEP;
        vk_pipeline_depth_stencil_state_create_info_.front.passOp = VK_STENCIL_OP_KEEP;
        vk_pipeline_depth_stencil_state_create_info_.front.depthFailOp = VK_STENCIL_OP_KEEP;
        vk_pipeline_depth_stencil_state_create_info_.back =
            vk_pipeline_depth_stencil_state_create_info_.front;
        break;
    }
  }

  /* VK_KHR_dynamic_rendering */
  if (extensions.dynamic_rendering) {
    vk_pipeline_rendering_create_info_.depthAttachmentFormat =
        graphics_info.fragment_out.depth_attachment_format;
    vk_pipeline_rendering_create_info_.stencilAttachmentFormat =
        graphics_info.fragment_out.stencil_attachment_format;
    vk_pipeline_rendering_create_info_.colorAttachmentCount =
        graphics_info.fragment_out.color_attachment_formats.size();
    vk_pipeline_rendering_create_info_.pColorAttachmentFormats =
        graphics_info.fragment_out.color_attachment_formats.data();
  }
  else {
    BLI_assert(ELEM(
        vk_graphics_pipeline_create_info_.pNext, &vk_pipeline_rendering_create_info_, nullptr));
    vk_graphics_pipeline_create_info_.pNext = nullptr;
    vk_graphics_pipeline_create_info_.renderPass = graphics_info.fragment_out.vk_render_pass;
  }

  /* Common values */
  vk_graphics_pipeline_create_info_.layout = graphics_info.vk_pipeline_layout;
  /* TODO: based on `vk_pipeline_base` we should update the flags. */
  vk_graphics_pipeline_create_info_.basePipelineHandle = vk_pipeline_base;

  /* Build pipeline. */
  VKBackend &backend = VKBackend::get();
  VKDevice &device = backend.device;
  if (device.extensions_get().descriptor_buffer) {
    vk_graphics_pipeline_create_info_.flags = VK_PIPELINE_CREATE_DESCRIPTOR_BUFFER_BIT_EXT;
  }

  VkPipeline pipeline = VK_NULL_HANDLE;
  const VkResult created = vkCreateGraphicsPipelines(device.vk_handle(),
      is_static_shader ? vk_pipeline_cache_static_ :
                         vk_pipeline_cache_non_static_,
      1,
      &vk_graphics_pipeline_create_info_,
      nullptr,
      &pipeline);
  if (created == VK_SUCCESS && pipeline != VK_NULL_HANDLE) {
    graphic_pipelines_.add(graphics_info, pipeline);
  }
  else {
#ifdef JINZHAO_VK_CACHE_ON
    /* The pool mutex serializes this counter. Do not log names or handles. */
    static unsigned reported = 0;
    if (reported < 4) {
      ++reported;
      OH_LOG_ERROR(LOG_APP, "JZVK57 graphics create=%{public}d empty=%{public}d",
                   int(created), int(pipeline == VK_NULL_HANDLE));
    }
#endif
    /* A speculative compile may be retried on demand. Always reset the shared create info. */
    pipeline = VK_NULL_HANDLE;
  }

  /* Reset values to initial value. */
  specialization_info_reset();
  vk_graphics_pipeline_create_info_.flags = 0;
  vk_graphics_pipeline_create_info_.stageCount = 0;
  vk_graphics_pipeline_create_info_.layout = VK_NULL_HANDLE;
  vk_graphics_pipeline_create_info_.basePipelineHandle = VK_NULL_HANDLE;
  vk_graphics_pipeline_create_info_.renderPass = VK_NULL_HANDLE;
  for (VkPipelineShaderStageCreateInfo &info :
       MutableSpan<VkPipelineShaderStageCreateInfo>(vk_pipeline_shader_stage_create_info_, 3))
  {
    info.module = VK_NULL_HANDLE;
    info.pSpecializationInfo = nullptr;
  }
  vk_pipeline_input_assembly_state_create_info_.topology = VK_PRIMITIVE_TOPOLOGY_POINT_LIST;
  vk_pipeline_input_assembly_state_create_info_.primitiveRestartEnable = VK_TRUE;
  vk_pipeline_vertex_input_state_create_info_.pVertexAttributeDescriptions = nullptr;
  vk_pipeline_vertex_input_state_create_info_.vertexAttributeDescriptionCount = 0;
  vk_pipeline_vertex_input_state_create_info_.pVertexBindingDescriptions = nullptr;
  vk_pipeline_vertex_input_state_create_info_.vertexBindingDescriptionCount = 0;
  vk_pipeline_rasterization_state_create_info_.frontFace = VK_FRONT_FACE_CLOCKWISE;
  vk_pipeline_rasterization_state_create_info_.cullMode = VK_CULL_MODE_NONE;
  vk_pipeline_rasterization_state_create_info_.depthBiasEnable = VK_FALSE;
  vk_pipeline_rasterization_state_create_info_.depthBiasSlopeFactor = 0.0f;
  vk_pipeline_rasterization_state_create_info_.depthBiasConstantFactor = 0.0f;
  vk_pipeline_rasterization_state_create_info_.depthBiasClamp = 0.0f;
  vk_pipeline_rasterization_state_create_info_.frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE;
  vk_pipeline_rasterization_provoking_vertex_state_info_.provokingVertexMode =
      VK_PROVOKING_VERTEX_MODE_LAST_VERTEX_EXT;
  vk_pipeline_viewport_state_create_info_.pScissors = nullptr;
  vk_pipeline_viewport_state_create_info_.scissorCount = 0;
  vk_pipeline_viewport_state_create_info_.pViewports = nullptr;
  vk_pipeline_viewport_state_create_info_.viewportCount = 0;
  vk_pipeline_color_blend_state_create_info_.attachmentCount = 0;
  vk_pipeline_color_blend_state_create_info_.logicOpEnable = VK_FALSE;
  vk_pipeline_color_blend_state_create_info_.pAttachments = nullptr;
  vk_pipeline_rendering_create_info_.colorAttachmentCount = 0;
  vk_pipeline_rendering_create_info_.depthAttachmentFormat = VK_FORMAT_UNDEFINED;
  vk_pipeline_rendering_create_info_.pColorAttachmentFormats = nullptr;
  vk_pipeline_rendering_create_info_.stencilAttachmentFormat = VK_FORMAT_UNDEFINED;
  vk_pipeline_depth_stencil_state_create_info_.depthTestEnable = VK_FALSE;
  vk_pipeline_depth_stencil_state_create_info_.depthWriteEnable = VK_FALSE;
  vk_pipeline_depth_stencil_state_create_info_.depthCompareOp = VK_COMPARE_OP_NEVER;
  vk_pipeline_depth_stencil_state_create_info_.stencilTestEnable = VK_FALSE;
  vk_pipeline_depth_stencil_state_create_info_.front = {};
  vk_pipeline_depth_stencil_state_create_info_.back = {};
  vk_graphics_pipeline_create_info_.pDepthStencilState = nullptr;

  return pipeline;
}

void VKPipelinePool::discard(VKDiscardPool &discard_pool, VkPipelineLayout vk_pipeline_layout)
{
  std::scoped_lock lock(mutex_);
  compute_pipelines_.remove_if([&](auto item) {
    if (item.key.vk_pipeline_layout == vk_pipeline_layout) {
      discard_pool.discard_pipeline(item.value);
      return true;
    }
    return false;
  });
  graphic_pipelines_.remove_if([&](auto item) {
    if (item.key.vk_pipeline_layout == vk_pipeline_layout) {
      discard_pool.discard_pipeline(item.value);
      return true;
    }
    return false;
  });
}

void VKPipelinePool::free_data()
{
  std::scoped_lock lock(mutex_);
  VKDevice &device = VKBackend::get().device;
  for (VkPipeline &vk_pipeline : graphic_pipelines_.values()) {
    vkDestroyPipeline(device.vk_handle(), vk_pipeline, nullptr);
  }
  graphic_pipelines_.clear();
  for (VkPipeline &vk_pipeline : compute_pipelines_.values()) {
    vkDestroyPipeline(device.vk_handle(), vk_pipeline, nullptr);
  }
  compute_pipelines_.clear();

  vkDestroyPipelineCache(device.vk_handle(), vk_pipeline_cache_static_, nullptr);
  vkDestroyPipelineCache(device.vk_handle(), vk_pipeline_cache_non_static_, nullptr);
}

/* -------------------------------------------------------------------- */
/** \name Persistent cache
 * \{ */

#ifdef JINZHAO_VK_CACHE_ON
namespace {
namespace jinzhao_cache {

static constexpr char filename[] = "static-v1.bin";
static constexpr char staging[] = "static-v1.pending";
static constexpr size_t cap = 16u * 1024u * 1024u;
static constexpr size_t prefix_size = 64;
static constexpr size_t vk_header_size = 32;
static_assert(VK_UUID_SIZE == 16 && JINZHAO_VK_CACHE_BUILD <= UINT32_MAX);

struct Descriptor {
  int fd = -1;
  Descriptor() = default;
  explicit Descriptor(int value) : fd(value) {}
  Descriptor(const Descriptor &) = delete;
  Descriptor &operator=(const Descriptor &) = delete;

  bool finish()
  {
    int old = fd;
    fd = -1;
    /* close can release the descriptor even on failure. Never retry it. */
    return old < 0 || close(old) == 0;
  }

  ~Descriptor()
  {
    finish();
  }

  bool enter(const char *name, bool leaf = false)
  {
    if (fd < 0) {
      return false;
    }
    int child = openat(fd, name, (leaf ? O_RDONLY : O_PATH) | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    finish();
    fd = child;
    return fd >= 0;
  }
};

static bool private_dir(int fd, bool exclusive)
{
  struct stat st = {};
  return fstat(fd, &st) == 0 && S_ISDIR(st.st_mode) && st.st_uid == geteuid() &&
         (st.st_mode & 0700) == 0700 && !(st.st_mode & (exclusive ? 0077 : 0022));
}

/* The host's filesDir selects a known sandbox layout. No input becomes a path component. */
static bool directory(Descriptor &dir, bool writing)
{
  const char *root = getenv("BLENDER_OHOS_ROOT");
  if (!root) {
    return false;
  }
  const bool module = strcmp(root, "/data/storage/el2/base/haps/entry/files/blender") == 0;
  if (!module && strcmp(root, "/data/storage/el2/base/files/blender") != 0) {
    return false;
  }
  dir.fd = open("/", O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
  if (!dir.enter("data") || !dir.enter("storage") || !dir.enter("el2") || !dir.enter("base") ||
      (module && (!dir.enter("haps") || !dir.enter("entry"))) || !dir.enter("cache") ||
      !private_dir(dir.fd, false))
  {
    return false;
  }
  if (writing && mkdirat(dir.fd, "jinzhao-vk", 0700) != 0 && errno != EEXIST) {
    return false;
  }
  return dir.enter("jinzhao-vk", true) && private_dir(dir.fd, true);
}

static bool private_file(const struct stat &st)
{
  return S_ISREG(st.st_mode) && st.st_uid == geteuid() && st.st_nlink == 1 && !(st.st_mode & 0077);
}

static bool named(int dir, const char *name, const struct stat &expected)
{
  struct stat st = {};
  return fstatat(dir, name, &st, AT_SYMLINK_NOFOLLOW) == 0 && private_file(st) &&
         st.st_dev == expected.st_dev && st.st_ino == expected.st_ino;
}

/* A zero mode denotes a missing file. Reject unreadable metadata. */
static bool destination(int dir, struct stat &st)
{
  if (fstatat(dir, filename, &st, AT_SYMLINK_NOFOLLOW) == 0) {
    return private_file(st);
  }
  if (errno != ENOENT) {
    return false;
  }
  st = {};
  return true;
}

static bool same_entry(const struct stat &a, const struct stat &b)
{
  return a.st_mode == b.st_mode &&
         (!a.st_mode || (a.st_dev == b.st_dev && a.st_ino == b.st_ino && a.st_size == b.st_size));
}

static bool still_current(int dir, const struct stat &before)
{
  struct stat current = {};
  return destination(dir, current) && same_entry(current, before);
}

static void put32(uint8_t *p, uint32_t v)
{
  for (int i = 0; i < 4; i++) {
    p[i] = uint8_t(v >> (i * 8));
  }
}

static bool vk_header(const VkPhysicalDeviceProperties &props, const uint8_t *data, size_t size)
{
  uint8_t expected[vk_header_size] = {};
  put32(expected, vk_header_size);
  put32(expected + 4, VK_PIPELINE_CACHE_HEADER_VERSION_ONE);
  put32(expected + 8, props.vendorID);
  put32(expected + 12, props.deviceID);
  memcpy(expected + 16, props.pipelineCacheUUID, VK_UUID_SIZE);
  return size >= vk_header_size && size <= cap && memcmp(expected, data, vk_header_size) == 0;
}

/* Explicit little-endian layout without padding. CRC guards against accidental corruption. */
static void prefix(uint8_t *out, const VkPhysicalDeviceProperties &props, size_t size)
{
  memcpy(out, "JZVK", 4);
  put32(out + 4, 1);
  put32(out + 8, JINZHAO_VK_CACHE_BUILD);
  put32(out + 12, BLENDER_VERSION);
  put32(out + 16, BLENDER_VERSION_PATCH);
  put32(out + 20, props.vendorID);
  put32(out + 24, props.deviceID);
  put32(out + 28, props.driverVersion);
  put32(out + 32, props.apiVersion);
  memcpy(out + 36, props.pipelineCacheUUID, VK_UUID_SIZE);
  put32(out + 52, uint32_t(size));
  put32(out + 56, sizeof(void *));
}

static bool read_all(int fd, uint8_t *data, size_t length)
{
  while (length) {
    const ssize_t n = read(fd, data, length);
    if (n < 0 && errno == EINTR) {
      continue;
    }
    if (n <= 0) {
      return false;
    }
    length -= size_t(n);
    data += n;
  }
  return true;
}

static bool write_all(int fd, const uint8_t *data, size_t length)
{
  while (length) {
    const ssize_t n = write(fd, data, length);
    if (n < 0 && errno == EINTR) {
      continue;
    }
    if (n <= 0) {
      return false;
    }
    length -= size_t(n);
    data += n;
  }
  return true;
}

/* Keep at most one small, fully validated startup payload for the device
 * lifetime. Never retain the file descriptor or reread the file at shutdown.
 * A newer entry (or cache eviction) by the OS is left alone if the driver has
 * nothing new to contribute. The handle slot identifies the owning pool. */
struct ReleaseBytes {
  void operator()(uint8_t *data) const
  {
    free(data);
  }
};

struct WarmBytes {
  VkPipelineCache handle = VK_NULL_HANDLE;
  size_t size = 0;
  std::unique_ptr<uint8_t, ReleaseBytes> data;

  bool matches(VkPipelineCache cache, const uint8_t *payload, size_t length) const
  {
    return handle == cache && size == length && data && memcmp(data.get(), payload, size) == 0;
  }
};

struct WarmSlot {
  std::mutex mutex;
  const VkPipelineCache *owner = nullptr;
  WarmBytes saved;

  void remember(const VkPipelineCache &installed, uint8_t *&payload, size_t size)
  {
    constexpr size_t limit = 256u * 1024u;
    if (size <= vk_header_size || size > limit) {
      return;
    }
    std::scoped_lock lock(mutex);
    owner = &installed;
    saved.handle = installed;
    saved.size = size;
    saved.data.reset(payload);
    payload = nullptr;
  }

  WarmBytes take(const VkPipelineCache &installed)
  {
    std::scoped_lock lock(mutex);
    if (owner != &installed) {
      return {};
    }
    owner = nullptr;
    return std::move(saved);
  }
};

static WarmSlot warm;

/* Internal build. Count host wall time for one lifecycle call, including any
 * wait for the pipeline lock. Emit only constant labels, sizes and durations. */
struct CacheTrace {
  using Clock = std::chrono::steady_clock;
  Clock::time_point start = Clock::now();
  Clock::duration driver{};
  Clock::duration publish_time{};
  const char *operation;
  const char *status = "disabled";
  size_t bytes = 0;
  size_t held = 0;

  explicit CacheTrace(const char *op) : operation(op) {}

  template<typename Function> VkResult driver_call(const Function &fn)
  {
    const auto t = Clock::now();
    const VkResult result = fn();
    driver += Clock::now() - t;
    return result;
  }

  static unsigned us(Clock::duration duration)
  {
    const auto value = std::chrono::duration_cast<std::chrono::microseconds>(duration).count();
    return value < 0 ? 0u : (value > UINT32_MAX ? UINT32_MAX : unsigned(value));
  }

  ~CacheTrace()
  {
    const unsigned elapsed = us(Clock::now() - start);
    OH_LOG_INFO(LOG_APP,
                "JZVK56 op=%{public}s state=%{public}s bytes=%{public}u held=%{public}u "
                "wall_us=%{public}u driver_us=%{public}u publish_us=%{public}u",
                operation, status, unsigned(bytes), unsigned(held),
                elapsed, us(driver), us(publish_time));
  }
};

static void restore(VKDevice &device, VkPipelineCache &cache, CacheTrace &trace)
{
  trace.status = "cold";
  Descriptor dir;
  if (!directory(dir, false)) {
    return;
  }
  Descriptor file(openat(dir.fd, filename, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK));
  struct stat st = {};
  if (file.fd < 0 || fstat(file.fd, &st) != 0 || !private_file(st) ||
      st.st_size < off_t(prefix_size + vk_header_size) || st.st_size > off_t(prefix_size + cap))
  {
    return;
  }
  const size_t size = size_t(st.st_size) - prefix_size;
  const auto &props = device.physical_device_properties_get();
  uint8_t actual[prefix_size], expected[prefix_size];
  prefix(expected, props, size);
  if (!read_all(file.fd, actual, sizeof(actual)) || memcmp(expected, actual, 60) != 0) {
    return;
  }
  auto *data = static_cast<uint8_t *>(malloc(size));
  if (!data) {
    return;
  }
  uint8_t extra;
  if (read_all(file.fd, data, size) && read(file.fd, &extra, 1) == 0 && file.finish() &&
      vk_header(props, data, size))
  {
    put32(expected + 60, uint32_t(crc32(0, data, unsigned(size))));
    if (memcmp(expected + 60, actual + 60, 4) == 0) {
      VkPipelineCacheCreateInfo info = {};
      info.sType = VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO;
      info.initialDataSize = size;
      info.pInitialData = data;
      VkPipelineCache restored = VK_NULL_HANDLE;
      /* A failed or unsupported load must not invalidate the existing empty cache. */
      trace.status = "rejected";
      trace.bytes = size;
      if (trace.driver_call([&]() {
            return vkCreatePipelineCache(device.vk_handle(), &info, nullptr, &restored);
          }) == VK_SUCCESS &&
          restored != VK_NULL_HANDLE)
      {
        const VkPipelineCache previous = cache;
        cache = restored;
        warm.remember(cache, data, size);
        trace.status = "restored";
        trace.held = data ? 0 : size;
        OH_LOG_INFO(LOG_APP, "JZVK51 cache=restored bytes=%{public}u", unsigned(size));

        if (previous != VK_NULL_HANDLE) {
          vkDestroyPipelineCache(device.vk_handle(), previous, nullptr);
        }
      }
    }
  }
  if (data) {
    free(data);
  }
}

static const char *publish(int dir, const uint8_t *header, const uint8_t *data, size_t size)
{
  /* Cooperating writers use the private directory as a non-blocking lock. A crashed writer
   * can leave only the reserved pending name, never a partially replaced live file. */
  struct stat before = {};
  if (flock(dir, LOCK_EX | LOCK_NB) != 0 || !destination(dir, before)) {
    return "not-written";
  }
  struct stat old = {};
  if (fstatat(dir, staging, &old, AT_SYMLINK_NOFOLLOW) == 0) {
    if (!private_file(old) || unlinkat(dir, staging, 0) != 0) {
      return "not-written";
    }
  }
  else if (errno != ENOENT) {
    return "not-written";
  }
  Descriptor temp(openat(dir, staging, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600));
  struct stat st = {};
  if (temp.fd < 0 || fstat(temp.fd, &st) != 0 || !private_file(st)) {
    return "not-written";
  }
  if (write_all(temp.fd, header, prefix_size) && write_all(temp.fd, data, size) &&
      fsync(temp.fd) == 0 && temp.finish() && named(dir, staging, st) &&
      still_current(dir, before) &&
      renameat(dir, staging, dir, filename) == 0)
  {
    /* Commit already happened. Directory sync is best-effort on sandbox filesystems. */
    const bool durable = fsync(dir) == 0;
    OH_LOG_INFO(LOG_APP, "JZVK51 cache=published bytes=%{public}u", unsigned(size));
    return durable ? "published" : "dir-sync-failed";
  }
  else if (named(dir, staging, st)) {
    unlinkat(dir, staging, 0);
  }
  return "not-written";
}

static void persist(VKDevice &device,
                    VkPipelineCache cache,
                    const WarmBytes &initial,
                    CacheTrace &trace)
{
  trace.status = "no-cache";
  if (cache == VK_NULL_HANDLE) {
    return;
  }
  Descriptor dir;
  trace.status = "no-dir";
  if (!directory(dir, true)) {
    return;
  }
  const VkDevice handle = device.vk_handle();
  const auto get_data = reinterpret_cast<PFN_vkGetPipelineCacheData>(
      vkGetDeviceProcAddr(handle, "vkGetPipelineCacheData"));
  size_t size = 0;
  trace.status = "no-data";
  if (!get_data ||
      trace.driver_call([&]() { return get_data(handle, cache, &size, nullptr); }) != VK_SUCCESS ||
      size <= vk_header_size || size > cap)
  {
    return;
  }
  auto *data = static_cast<uint8_t *>(malloc(size));
  if (!data) {
    return;
  }
  trace.bytes = size;
  size_t written = size;
  const auto &props = device.physical_device_properties_get();
  if (trace.driver_call([&]() { return get_data(handle, cache, &written, data); }) == VK_SUCCESS &&
      written == size &&
      vk_header(props, data, size))
  {
    if (initial.matches(cache, data, size)) {
      trace.status = "same";
      OH_LOG_INFO(LOG_APP, "JZVK56 cache=unchanged bytes=%{public}u", unsigned(size));
    }
    else {
      uint8_t header[prefix_size];
      prefix(header, props, size);
      put32(header + 60, uint32_t(crc32(0, data, unsigned(size))));
      const auto began = CacheTrace::Clock::now();
      trace.status = publish(dir.fd, header, data, size);
      trace.publish_time = CacheTrace::Clock::now() - began;
    }
  }
  free(data);
}

}  // namespace jinzhao_cache
}  // namespace
#elif defined(WITH_BUILDINFO)
struct VKPipelineCachePrefixHeader {
  /* `BC` stands for "Blender Cache" + 2 bytes for file versioning. */
  uint32_t magic = 0xBC00;
  uint32_t blender_version = BLENDER_VERSION;
  uint32_t blender_version_patch = BLENDER_VERSION_PATCH;
  char commit_hash[8];
  uint32_t data_size;
  uint32_t vendor_id;
  uint32_t device_id;
  uint32_t driver_version;
  uint8_t pipeline_cache_uuid[VK_UUID_SIZE];

  VKPipelineCachePrefixHeader()
  {
    const VKDevice &device = VKBackend::get().device;
    data_size = 0;
    const VkPhysicalDeviceProperties &properties = device.physical_device_properties_get();
    vendor_id = properties.vendorID;
    device_id = properties.deviceID;
    driver_version = properties.driverVersion;
    memcpy(&pipeline_cache_uuid, &properties.pipelineCacheUUID, VK_UUID_SIZE);

    memset(commit_hash, 0, sizeof(commit_hash));
    STRNCPY(commit_hash, build_hash);
  }
};

static std::string pipeline_cache_filepath_get()
{
  static char tmp_dir_buffer[1024];
  BKE_appdir_folder_caches(tmp_dir_buffer, sizeof(tmp_dir_buffer));

  std::string cache_dir = std::string(tmp_dir_buffer) + "vk-pipeline-cache" + SEP_STR;
  BLI_dir_create_recursive(cache_dir.c_str());
  std::string cache_file = cache_dir + "static.bin";
  return cache_file;
}
#endif

void VKPipelinePool::read_from_disk()
{
#ifdef JINZHAO_VK_CACHE_ON
  jinzhao_cache::CacheTrace trace("read");
  /* init() has just created the empty handles. Never discard a live cache during a later call. */
  std::scoped_lock lock(mutex_);
  jinzhao_cache::warm.take(vk_pipeline_cache_static_);
  if (!(G.debug & G_DEBUG_GPU) && compute_pipelines_.is_empty() && graphic_pipelines_.is_empty()) {
    const VkPipelineCache empty = vk_pipeline_cache_static_;
    jinzhao_cache::restore(VKBackend::get().device, vk_pipeline_cache_static_, trace);
    if (empty == vk_pipeline_cache_static_) {
      OH_LOG_INFO(LOG_APP, "JZVK51 cache=cold");
    }
  }
#elif defined(WITH_BUILDINFO)
  /* Don't read the shader cache when GPU debugging is enabled. When enabled we use different
   * shaders and compilation settings. Previous generated pipelines will not be used. */
  if (bool(G.debug & G_DEBUG_GPU)) {
    return;
  }

  std::string cache_file = pipeline_cache_filepath_get();
  if (!BLI_exists(cache_file.c_str())) {
    return;
  }

  /* Prevent old cache files from being deleted if they're still being used. */
  BLI_file_touch(cache_file.c_str());
  /* Read cached binary. */
  fstream file(cache_file, std::ios::binary | std::ios::in | std::ios::ate);
  std::streamsize data_size = file.tellg();
  file.seekg(0, std::ios::beg);
  void *buffer = MEM_mallocN(data_size, __func__);
  file.read(reinterpret_cast<char *>(buffer), data_size);
  file.close();

  /* Validate the prefix header. */
  VKPipelineCachePrefixHeader prefix;
  VKPipelineCachePrefixHeader &read_prefix = *static_cast<VKPipelineCachePrefixHeader *>(buffer);
  prefix.data_size = read_prefix.data_size;
  if (memcmp(&read_prefix, &prefix, sizeof(VKPipelineCachePrefixHeader)) != 0) {
    /* Headers are different, most likely the cache will not work and potentially crash the driver.
     * [https://medium.com/@zeuxcg/creating-a-robust-pipeline-cache-with-vulkan-961d09416cda]
     */
    MEM_freeN(buffer);
    CLOG_INFO(&LOG,
              1,
              "Pipeline cache on disk [%s] is ignored as it was written by a different driver or "
              "Blender version. Cache will be overwritten when exiting.",
              cache_file.c_str());
    return;
  }

  CLOG_INFO(&LOG, 1, "Initialize static pipeline cache from disk [%s].", cache_file.c_str());
  VKDevice &device = VKBackend::get().device;
  VkPipelineCacheCreateInfo create_info = {};
  create_info.sType = VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO;
  create_info.initialDataSize = read_prefix.data_size;
  create_info.pInitialData = static_cast<uint8_t *>(buffer) + sizeof(VKPipelineCachePrefixHeader);
  VkPipelineCache vk_pipeline_cache = VK_NULL_HANDLE;
  vkCreatePipelineCache(device.vk_handle(), &create_info, nullptr, &vk_pipeline_cache);
  MEM_freeN(buffer);

  vkMergePipelineCaches(device.vk_handle(), vk_pipeline_cache_static_, 1, &vk_pipeline_cache);
  vkDestroyPipelineCache(device.vk_handle(), vk_pipeline_cache, nullptr);
#endif
}

void VKPipelinePool::write_to_disk()
{
#ifdef JINZHAO_VK_CACHE_ON
  jinzhao_cache::CacheTrace trace("write");
  /* Called during device deinit, after submission workers have stopped. */
  std::scoped_lock lock(mutex_);
  auto initial = jinzhao_cache::warm.take(vk_pipeline_cache_static_);
  trace.held = initial.data ? initial.size : 0;
  /* The worker has stopped and its failure remains latched until the next device init.
   * Preserve a good disk entry after e.g. device loss, and never query that lost device. */
  if (!(G.debug & G_DEBUG_GPU)) {
    if (jinzhao_vk_submission_status() == VK_SUCCESS) {
      jinzhao_cache::persist(VKBackend::get().device, vk_pipeline_cache_static_, initial, trace);
    }
    else {
      trace.status = "fault";
    }
  }
#elif defined(WITH_BUILDINFO)
  /* Don't write the pipeline cache when GPU debugging is enabled. When enabled we use different
   * shaders and compilation settings. Writing them to disk will clutter the pipeline cache. */
  if (bool(G.debug & G_DEBUG_GPU)) {
    return;
  }

  VKDevice &device = VKBackend::get().device;
  size_t data_size;
  vkGetPipelineCacheData(device.vk_handle(), vk_pipeline_cache_static_, &data_size, nullptr);
  void *buffer = MEM_mallocN(data_size, __func__);
  vkGetPipelineCacheData(device.vk_handle(), vk_pipeline_cache_static_, &data_size, buffer);

  std::string cache_file = pipeline_cache_filepath_get();
  CLOG_INFO(&LOG, 1, "Writing static pipeline cache to disk [%s].", cache_file.c_str());

  fstream file(cache_file, std::ios::binary | std::ios::out);

  VKPipelineCachePrefixHeader header;
  header.data_size = data_size;
  file.write(reinterpret_cast<char *>(&header), sizeof(VKPipelineCachePrefixHeader));
  file.write(static_cast<char *>(buffer), data_size);

  MEM_freeN(buffer);
#endif
}

/* \} */

}  // namespace blender::gpu
