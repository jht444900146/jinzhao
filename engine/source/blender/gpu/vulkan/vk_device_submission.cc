/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <thread>

#include "BLI_mutex.hh"
#include "BLI_task.h"

#include "vk_device.hh"

#include "CLG_log.h"

static CLG_LogRef LOG = {"gpu.vulkan"};

namespace blender::gpu {

extern "C" __attribute__((visibility("hidden"))) void jinzhao_vk_report_submit(
    VkSemaphore acquire, VkSemaphore present, VkFence fence, VkResult result);

/* The OHOS backend owns one VKDevice shared by its windows. Keep this state
 * outside its public layout. Never signal a synthetic completion. */
static std::atomic<VkResult> jinzhao_failure{VK_SUCCESS};
static std::atomic<uint64_t> jinzhao_completed{0};
static std::atomic<bool> jinzhao_missing_pipeline{false};

__attribute__((visibility("hidden"))) VkResult jinzhao_vk_submission_status()
{
  return jinzhao_failure.load(std::memory_order_acquire);
}

__attribute__((visibility("hidden"))) uint64_t jinzhao_vk_observed_timeline()
{
  return jinzhao_completed.load(std::memory_order_acquire);
}

__attribute__((visibility("hidden"))) void jz_begin_device84()
{
  jinzhao_missing_pipeline.store(false, std::memory_order_release);
  jinzhao_completed.store(0, std::memory_order_release);
  jinzhao_failure.store(VK_SUCCESS, std::memory_order_release);
}

static void jinzhao_fail(VkResult error)
{
  VkResult ok = VK_SUCCESS;
  if (error != VK_SUCCESS && jinzhao_failure.compare_exchange_strong(ok, error)) {
    CLOG_ERROR(&LOG, "Vulkan submission stopped, result=%d", int(error));
  }
}


/* -------------------------------------------------------------------- */
/** \name Render graph
 * \{ */

struct VKRenderGraphWait {
  blender::Mutex is_submitted_mutex;
  std::condition_variable_any is_submitted_condition;
  bool is_submitted = false;
  VkResult result = VK_NOT_READY;
};

/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Record after the graph, before signaling this task's timeline value. Host reads
 * also need this dependency when the allocation is host coherent. */
template<typename Commands>
static void jz_host_barrier83(Commands &commands, VkBuffer buffer)
{
  if (buffer == VK_NULL_HANDLE) {
    return;
  }
  VkBufferMemoryBarrier b{};
  b.sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER;
  b.srcAccessMask = VK_ACCESS_MEMORY_WRITE_BIT;
  b.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
  b.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
  b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
  b.buffer = buffer;
  b.offset = 0;
  b.size = VK_WHOLE_SIZE;
  commands.pipeline_barrier(VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
                            VK_PIPELINE_STAGE_HOST_BIT,
                            0, 0, nullptr, 1, &b, 0, nullptr);
}

/* The existing status gates all submissions and readbacks. Never publish a
 * terminal cache failure while earlier work may still access this allocation. */
void VKDevice::report_cache_failure(VkResult result)
{
  if (result == VK_SUCCESS) {
    return;
  }
  /* No work for this device generation can have been enqueued during
   * dummy-buffer initialization. Do not drain GHOST's queue here. */
  if (submission_pool_ == nullptr && !is_initialized_) {
    jinzhao_fail(result);
    return;
  }
  std::scoped_lock lock(*queue_mutex_);
  const VkResult drained = vkQueueWaitIdle(vk_queue_);
  jinzhao_fail(drained == VK_SUCCESS ? result : drained);
}

struct VKRenderGraphSubmitTask {
  VkBuffer host_read;
  render_graph::VKRenderGraph *render_graph;
  uint64_t timeline;
  bool submit_to_device;
  VkPipelineStageFlags wait_dst_stage_mask;
  VkSemaphore wait_semaphore;
  VkSemaphore signal_semaphore;
  VkFence signal_fence;
  VKRenderGraphWait *wait_for_submission;
};

static void jinzhao_notify(VKRenderGraphSubmitTask *task, VkResult result)
{
  if (VKRenderGraphWait *wait = task->wait_for_submission) {
    std::unique_lock<blender::Mutex> lock(wait->is_submitted_mutex);
    wait->result = result;
    wait->is_submitted = true;
    wait->is_submitted_condition.notify_one();
  }
}

TimelineValue VKDevice::render_graph_submit(render_graph::VKRenderGraph *render_graph,
                                            VKDiscardPool &context_discard_pool,
                                            bool submit_to_device,
                                            bool wait_for_completion,
                                            VkPipelineStageFlags wait_dst_stage_mask,
                                            VkSemaphore wait_semaphore,
                                            VkSemaphore signal_semaphore,
                                            VkFence signal_fence)
{
  return render_graph_submit_impl(VK_NULL_HANDLE, render_graph, context_discard_pool, submit_to_device,
                                  wait_for_completion, wait_dst_stage_mask, wait_semaphore,
                                  signal_semaphore, signal_fence);
}

TimelineValue VKDevice::render_graph_submit_impl(
    VkBuffer host_read,
    render_graph::VKRenderGraph *render_graph,
                                            VKDiscardPool &context_discard_pool,
                                            bool submit_to_device,
                                            bool wait_for_completion,
                                            VkPipelineStageFlags wait_dst_stage_mask,
                                            VkSemaphore wait_semaphore,
                                            VkSemaphore signal_semaphore,
                                            VkFence signal_fence)
{
  /* A mapped buffer may have last been written by a previous graph. A
   * barrier-only submit still needs a real timeline value in that case. */
  if ((render_graph->is_empty() && host_read == VK_NULL_HANDLE) ||
      (host_read != VK_NULL_HANDLE && !submit_to_device) ||
      jinzhao_vk_submission_status() != VK_SUCCESS ||
      (!submit_to_device && (signal_semaphore != VK_NULL_HANDLE || wait_for_completion))) {
    if (signal_semaphore != VK_NULL_HANDLE) {
      const VkResult result = jinzhao_vk_submission_status();
      jinzhao_vk_report_submit(wait_semaphore, signal_semaphore, signal_fence,
                               result == VK_SUCCESS ? VK_NOT_READY : result);
    }
    render_graph->reset();
    BLI_thread_queue_push(unused_render_graphs_, render_graph);
    return 0;
  }

  VKRenderGraphSubmitTask *submit_task = MEM_new<VKRenderGraphSubmitTask>(__func__);
  submit_task->host_read = host_read;
  submit_task->render_graph = render_graph;
  submit_task->submit_to_device = submit_to_device;
  submit_task->wait_dst_stage_mask = wait_dst_stage_mask;
  submit_task->wait_semaphore = wait_semaphore;
  submit_task->signal_semaphore = signal_semaphore;
  submit_task->signal_fence = signal_fence;
  submit_task->wait_for_submission = nullptr;

  /* We need to wait for submission as otherwise the signal semaphore can still not be in an
   * initial state. */
  const bool wait_for_submission = signal_semaphore != VK_NULL_HANDLE;
  VKRenderGraphWait wait_condition{};
  if (wait_for_submission) {
    submit_task->wait_for_submission = &wait_condition;
  }
  TimelineValue timeline = 0;
  {
    std::scoped_lock lock(orphaned_data.mutex_get());
    timeline = submit_task->timeline = submit_to_device ? ++timeline_value_ : timeline_value_ + 1;
    orphaned_data.timeline_ = timeline;
    orphaned_data.move_data(context_discard_pool, timeline);
    BLI_thread_queue_push(submitted_render_graphs_, submit_task);
  }
  submit_task = nullptr;

  if (wait_for_submission) {
    std::unique_lock<blender::Mutex> lock(wait_condition.is_submitted_mutex);
    wait_condition.is_submitted_condition.wait(lock, [&] { return wait_condition.is_submitted; });
    const VkResult result = wait_condition.result;
    lock.unlock();
    jinzhao_vk_report_submit(wait_semaphore, signal_semaphore, signal_fence, result);
    if (result != VK_SUCCESS) {
      return 0;
    }
  }

  if (wait_for_completion) {
    wait_for_timeline(timeline);
  }
  return timeline;
}

void VKDevice::wait_for_timeline(TimelineValue timeline)
{
  if (timeline == 0) {
    return;
  }
  VkSemaphoreWaitInfo vk_semaphore_wait_info = {
      VK_STRUCTURE_TYPE_SEMAPHORE_WAIT_INFO, nullptr, 0, 1, &vk_timeline_semaphore_, &timeline};
  while (jinzhao_vk_submission_status() == VK_SUCCESS) {
    const VkResult result = vkWaitSemaphores(vk_device_, &vk_semaphore_wait_info, 50000000ULL);
    if (result == VK_TIMEOUT) {
      continue; /* Slow renders can still finish. Failed submits must wake us. */
    }
    if (result != VK_SUCCESS) {
      std::scoped_lock lock(*queue_mutex_);
      vkQueueWaitIdle(vk_queue_);
      jinzhao_fail(result);
    }
    return;
  }
}

void VKDevice::wait_queue_idle()
{
  std::scoped_lock lock(*queue_mutex_);
  jinzhao_fail(vkQueueWaitIdle(vk_queue_));
  /* Publish the terminal fault under the same lock as vkQueueSubmit and only
   * after draining prior work. The wait error, when present, takes priority. */
  if (jinzhao_missing_pipeline.load(std::memory_order_acquire)) {
    jinzhao_fail(VK_ERROR_INITIALIZATION_FAILED);
  }
}

__attribute__((visibility("hidden"))) void jinzhao_vk_reject_pipeline(VKDevice &device)
{
  if (jinzhao_vk_submission_status() == VK_SUCCESS) {
    jinzhao_missing_pipeline.store(true, std::memory_order_release);
    device.wait_queue_idle();
  }
}

render_graph::VKRenderGraph *VKDevice::render_graph_new()
{
  render_graph::VKRenderGraph *render_graph = static_cast<render_graph::VKRenderGraph *>(
      BLI_thread_queue_pop_timeout(unused_render_graphs_, 0));
  if (render_graph) {
    return render_graph;
  }

  std::scoped_lock lock(resources.mutex);
  render_graph = MEM_new<render_graph::VKRenderGraph>(__func__, resources);
  render_graphs_.append(render_graph);
  return render_graph;
}

void VKDevice::submission_runner(TaskPool *__restrict pool, void *task_data)
{
  CLOG_INFO(&LOG, 3, "submission runner has started");
  UNUSED_VARS(task_data);

  VKDevice *device = static_cast<VKDevice *>(BLI_task_pool_user_data(pool));
  VkCommandPool vk_command_pool = VK_NULL_HANDLE;
  VkCommandPoolCreateInfo vk_command_pool_create_info = {
      VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
      nullptr,
      VK_COMMAND_POOL_CREATE_TRANSIENT_BIT | VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,
      device->vk_queue_family_};
  const VkResult pool_result = vkCreateCommandPool(
      device->vk_device_, &vk_command_pool_create_info, nullptr, &vk_command_pool);
  if (pool_result != VK_SUCCESS || vk_command_pool == VK_NULL_HANDLE) {
    vk_command_pool = VK_NULL_HANDLE;
    jinzhao_fail(pool_result == VK_SUCCESS ? VK_ERROR_INITIALIZATION_FAILED : pool_result);
  }

  render_graph::VKScheduler scheduler;
  render_graph::VKCommandBuilder command_builder;
  Vector<VkCommandBuffer> command_buffers_unused;
  TimelineResources<VkCommandBuffer> command_buffers_in_use;
  VkCommandBuffer vk_command_buffer = VK_NULL_HANDLE;
  Vector<VkCommandBuffer> unsubmitted_command_buffers;
  Vector<VkSubmitInfo> submit_infos;
  submit_infos.reserve(2);
  std::optional<render_graph::VKCommandBufferWrapper> command_buffer;
  uint64_t previous_gc_timeline = 0;
  uint64_t last_submitted = 0;
  auto recycle = [&](VKRenderGraphSubmitTask *task) {
    task->render_graph->reset();
    BLI_thread_queue_push(device->unused_render_graphs_, task->render_graph);
    MEM_delete<VKRenderGraphSubmitTask>(task);
  };
  auto stop_queue = [&](VkResult result) {
    std::scoped_lock lock(*device->queue_mutex_);
    vkQueueWaitIdle(device->vk_queue_);
    jinzhao_fail(result);
  };

  CLOG_INFO(&LOG, 3, "submission runner initialized");
  while (!BLI_task_pool_current_canceled(pool)) {
    VKRenderGraphSubmitTask *submit_task = static_cast<VKRenderGraphSubmitTask *>(
        BLI_thread_queue_pop_timeout(device->submitted_render_graphs_, 1));
    if (submit_task == nullptr) {
      continue;
    }
    uint64_t current_timeline = previous_gc_timeline;
    /* Skip the driver round trip when no submitted work can have progressed.
     * Resource GC consumes this same confirmed sample, never another query. */
    if (jinzhao_vk_submission_status() == VK_SUCCESS && current_timeline < last_submitted) {
      const VkResult counter_result = vkGetSemaphoreCounterValue(
          device->vk_device_, device->vk_timeline_semaphore_, &current_timeline);
      if (counter_result != VK_SUCCESS) {
        stop_queue(counter_result);
      }
      else if (assign_if_different(previous_gc_timeline, current_timeline)) {
        jinzhao_completed.store(current_timeline, std::memory_order_release);
        device->orphaned_data.destroy_discarded_resources(*device);
      }
    }
    if (const VkResult failure = jinzhao_vk_submission_status(); failure != VK_SUCCESS) {
      jinzhao_notify(submit_task, failure);
      recycle(submit_task);
      continue;
    }

    /* End current command buffer when we need to wait for a semaphore. In this case all previous
     * recorded commands can run before the wait semaphores. The commands that must be guarded by
     * the semaphores are part of the new submitted render graph. */
    if (submit_task->wait_semaphore != VK_NULL_HANDLE && command_buffer.has_value()) {
      command_buffer->end_recording();
      unsubmitted_command_buffers.append(vk_command_buffer);
      command_buffer.reset();
    }

    if (!command_buffer.has_value()) {
      /* Check for completed command buffers that can be reused. */
      if (command_buffers_unused.is_empty()) {
        command_buffers_in_use.remove_old(current_timeline,
                                          [&](VkCommandBuffer vk_command_buffer) {
                                            command_buffers_unused.append(vk_command_buffer);
                                          });
      }

      /* Create new command buffers when there are no left to be reused. */
      if (command_buffers_unused.is_empty()) {
        command_buffers_unused.resize(10, VK_NULL_HANDLE);
        VkCommandBufferAllocateInfo vk_command_buffer_allocate_info = {
            VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
            nullptr,
            vk_command_pool,
            VK_COMMAND_BUFFER_LEVEL_PRIMARY,
            10};
        const VkResult allocated = vkAllocateCommandBuffers(
            device->vk_device_, &vk_command_buffer_allocate_info, command_buffers_unused.data());
        if (allocated != VK_SUCCESS) {
          command_buffers_unused.clear();
          stop_queue(allocated);
          jinzhao_notify(submit_task, allocated);
          recycle(submit_task);
          continue;
        }
      };

      vk_command_buffer = command_buffers_unused.pop_last();
      command_buffer = std::make_optional<render_graph::VKCommandBufferWrapper>(
          vk_command_buffer, device->extensions_);
      command_buffer->begin_recording();
    }

    BLI_assert(vk_command_buffer != VK_NULL_HANDLE);

    render_graph::VKRenderGraph &render_graph = *submit_task->render_graph;
    Span<render_graph::NodeHandle> node_handles = scheduler.select_nodes(render_graph);
    {
      std::scoped_lock lock_resources(device->resources.mutex);
      command_builder.build_nodes(render_graph, *command_buffer, node_handles);
    }
    command_builder.record_commands(render_graph, *command_buffer, node_handles);
    jz_host_barrier83(*command_buffer, submit_task->host_read);

    if (submit_task->submit_to_device) {
      /* Create submit infos for previous command buffers. */
      submit_infos.clear();
      /* Keep pCommandBuffers valid when the final buffer is appended. */
      unsubmitted_command_buffers.reserve(unsubmitted_command_buffers.size() + 1);
      if (!unsubmitted_command_buffers.is_empty()) {
        VkSubmitInfo vk_submit_info = {VK_STRUCTURE_TYPE_SUBMIT_INFO,
                                       nullptr,
                                       0,
                                       nullptr,
                                       nullptr,
                                       uint32_t(unsubmitted_command_buffers.size()),
                                       unsubmitted_command_buffers.data(),
                                       0,
                                       nullptr};
        submit_infos.append(vk_submit_info);
      }

      /* Finalize current command buffer. */
      command_buffer->end_recording();
      unsubmitted_command_buffers.append(vk_command_buffer);

      uint32_t wait_semaphore_len = submit_task->wait_semaphore == VK_NULL_HANDLE ? 0 : 1;
      uint32_t signal_semaphore_len = submit_task->signal_semaphore == VK_NULL_HANDLE ? 1 : 2;
      VkSemaphore signal_semaphores[2] = {device->vk_timeline_semaphore_,
                                          submit_task->signal_semaphore};
      uint64_t signal_semaphore_values[2] = {submit_task->timeline, 0};

      VkTimelineSemaphoreSubmitInfo vk_timeline_semaphore_submit_info = {
          VK_STRUCTURE_TYPE_TIMELINE_SEMAPHORE_SUBMIT_INFO,
          nullptr,
          0,
          nullptr,
          signal_semaphore_len,
          signal_semaphore_values};
      VkSubmitInfo vk_submit_info = {VK_STRUCTURE_TYPE_SUBMIT_INFO,
                                     &vk_timeline_semaphore_submit_info,
                                     wait_semaphore_len,
                                     &submit_task->wait_semaphore,
                                     &submit_task->wait_dst_stage_mask,
                                     1,
                                     &unsubmitted_command_buffers.last(),
                                     signal_semaphore_len,
                                     signal_semaphores};
      submit_infos.append(vk_submit_info);

      VkResult submitted;
      {
        std::scoped_lock lock_queue(*device->queue_mutex_);
        submitted = jinzhao_vk_submission_status();
        if (submitted == VK_SUCCESS) {
          submitted = vkQueueSubmit(device->vk_queue_,
                                    submit_infos.size(),
                                    submit_infos.data(),
                                    submit_task->signal_fence);
          if (submitted != VK_SUCCESS) {
            vkQueueWaitIdle(device->vk_queue_);
            jinzhao_fail(submitted);
          }
        }
      }
      jinzhao_notify(submit_task, submitted);
      if (submitted != VK_SUCCESS) {
        command_buffer.reset();
        unsubmitted_command_buffers.clear();
        recycle(submit_task);
        continue;
      }
      last_submitted = submit_task->timeline;
      vk_command_buffer = VK_NULL_HANDLE;
      for (VkCommandBuffer vk_command_buffer : unsubmitted_command_buffers) {
        command_buffers_in_use.append_timeline(submit_task->timeline, vk_command_buffer);
      }
      unsubmitted_command_buffers.clear();
      command_buffer.reset();
    }

    recycle(submit_task);
  }
  CLOG_INFO(&LOG, 3, "submission runner is being canceled");

  /* Clear command buffers and pool */
  {
    std::scoped_lock lock(*device->queue_mutex_);
    jinzhao_fail(vkDeviceWaitIdle(device->vk_device_));
  }
  command_buffer.reset();
  /* Destroying the pool releases every buffer, including never-submitted ones. */
  if (vk_command_pool != VK_NULL_HANDLE) {
    vkDestroyCommandPool(device->vk_device_, vk_command_pool, nullptr);
  }
  CLOG_INFO(&LOG, 3, "submission runner finished");
}

void VKDevice::init_submission_pool()
{
  CLOG_INFO(&LOG, 3, "create submission pool");
  submission_pool_ = BLI_task_pool_create_background_serial(this, TASK_PRIORITY_HIGH);
  submitted_render_graphs_ = BLI_thread_queue_init();
  unused_render_graphs_ = BLI_thread_queue_init();

  /* Keep the same queue ownership and teardown path as semaphore failure.
   * A failure before submission pool creation belongs to this generation. */
  if (jinzhao_vk_submission_status() != VK_SUCCESS) {
    return;
  }

  VkSemaphoreTypeCreateInfo vk_semaphore_type_create_info = {
      VK_STRUCTURE_TYPE_SEMAPHORE_TYPE_CREATE_INFO, nullptr, VK_SEMAPHORE_TYPE_TIMELINE, 0};
  VkSemaphoreCreateInfo vk_semaphore_create_info = {
      VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO, &vk_semaphore_type_create_info, 0};
  const VkResult created = vkCreateSemaphore(
      vk_device_, &vk_semaphore_create_info, nullptr, &vk_timeline_semaphore_);
  if (created != VK_SUCCESS || vk_timeline_semaphore_ == VK_NULL_HANDLE) {
    vk_timeline_semaphore_ = VK_NULL_HANDLE;
    jinzhao_fail(created == VK_SUCCESS ? VK_ERROR_INITIALIZATION_FAILED : created);
    return;
  }

  BLI_task_pool_push(submission_pool_, VKDevice::submission_runner, nullptr, false, nullptr);
}

void VKDevice::deinit_submission_pool()
{
  CLOG_INFO(&LOG, 3, "cancelling submission pool");
  BLI_task_pool_cancel(submission_pool_);
  CLOG_INFO(&LOG, 3, "waiting for completion");
  BLI_task_pool_work_and_wait(submission_pool_);
  CLOG_INFO(&LOG, 3, "freeing submission pool");
  BLI_task_pool_free(submission_pool_);
  submission_pool_ = nullptr;

  while (!BLI_thread_queue_is_empty(submitted_render_graphs_)) {
    VKRenderGraphSubmitTask *submit_task = static_cast<VKRenderGraphSubmitTask *>(
        BLI_thread_queue_pop(submitted_render_graphs_));
    jinzhao_fail(VK_ERROR_DEVICE_LOST);
    jinzhao_notify(submit_task, jinzhao_vk_submission_status());
    submit_task->render_graph->reset();
    MEM_delete<VKRenderGraphSubmitTask>(submit_task);
  }
  BLI_thread_queue_free(submitted_render_graphs_);
  submitted_render_graphs_ = nullptr;
  BLI_thread_queue_free(unused_render_graphs_);
  unused_render_graphs_ = nullptr;

  if (vk_timeline_semaphore_ != VK_NULL_HANDLE) {
    vkDestroySemaphore(vk_device_, vk_timeline_semaphore_, nullptr);
  }
  vk_timeline_semaphore_ = VK_NULL_HANDLE;
}

/** \} */

}  // namespace blender::gpu
