/** \file
 * \ingroup GHOST
 */

#include "GHOST_SystemOHOS.hh"
#include "blender_ohos_api.h"
#include "GHOST_WindowOHOS.hh"

#include "GHOST_Event.hh"
#include "GHOST_EventButton.hh"
#include "GHOST_EventCursor.hh"
#include "GHOST_EventWheel.hh"
#include "GHOST_EventKey.hh"
#include "GHOST_TimerManager.hh"
#include "GHOST_WindowManager.hh"
#include "GHOST_EventKey.hh"

#ifdef WITH_VULKAN_BACKEND
#  include "GHOST_ContextVK.hh"
#endif

#include <algorithm>
#include <climits>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <thread>

#include <cstdlib>
#ifdef __OHOS__
#  include <hilog/log.h>
#  undef LOG_TAG
#  define LOG_TAG "BlenderGPU"
#  define LOGI(f, ...) OH_LOG_INFO(LOG_APP, f, ##__VA_ARGS__)
#  define LOGE(f, ...) OH_LOG_ERROR(LOG_APP, f, ##__VA_ARGS__)
#else
#  define LOGI(...) ((void)0)
#  define LOGE(...) ((void)0)
#endif

/* Globals set from the NAPI host (napi_init.cpp -> Blender_SetNativeWindow). */
extern "C" {
extern void *g_ghost_ohos_native_window;
extern uint32_t g_ghost_ohos_win_w;
extern uint32_t g_ghost_ohos_win_h;
}

extern "C" __attribute__((visibility("hidden")))
void jinzhao_ohos_motion_drain(uint32_t, uint32_t, uint32_t, bool);

namespace {
/* One OHOS GHOST instance. Access only under m_input_mutex after construction.
 * Keep queue entries and the ABI unchanged. Discard partial batches on retirement. */
struct JZ54Merges {
  uint32_t count = 0;
  bool partial = false;
  void note()
  {
    if (count < UINT32_MAX) {
      ++count;
    }
  }
};
JZ54Merges jz54_merged;
}  // namespace

GHOST_SystemOHOS::GHOST_SystemOHOS() : GHOST_System()
{
  jz54_merged = {};
}

GHOST_SystemOHOS::~GHOST_SystemOHOS() {}

GHOST_TSuccess GHOST_SystemOHOS::init()
{
  return GHOST_System::init();
}

/* --- Time --- */

uint64_t GHOST_SystemOHOS::getMilliSeconds() const
{
  using namespace std::chrono;
  return uint64_t(duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count());
}

/* --- Displays --- */

uint8_t GHOST_SystemOHOS::getNumDisplays() const
{
  return 1;
}

void GHOST_SystemOHOS::getMainDisplayDimensions(uint32_t &width, uint32_t &height) const
{
  width = g_ghost_ohos_win_w ? g_ghost_ohos_win_w : 1080;
  height = g_ghost_ohos_win_h ? g_ghost_ohos_win_h : 1920;
}

void GHOST_SystemOHOS::getAllDisplayDimensions(uint32_t &width, uint32_t &height) const
{
  getMainDisplayDimensions(width, height);
}

/* --- Windows --- */
GHOST_IWindow *GHOST_SystemOHOS::createWindow(const char *title, 
                                              int32_t left, int32_t top, 
                                              uint32_t width, uint32_t height, 
                                              GHOST_TWindowState state, 
                                              GHOST_GPUSettings gpuSettings, 
                                              const bool /*exclusive*/, 
                                              const bool /*is_dialog*/, 
                                              const GHOST_IWindow * /*parentWindow*/) 

{ 
  LOGI("[GHOST_OHOS] createWindow enter (title=%{public}s w=%{public}u h=%{public}u)", 
       title ? title : "(null)", width, height); 

#ifdef WITH_VULKAN_BACKEND
  gpuSettings.context_type = GHOST_kDrawingContextTypeVulkan;
#elif defined(GHOST_OHOS_HOST_TEST)
  gpuSettings.context_type = GHOST_kDrawingContextTypeNone;
#else
#  error "OHOS requires Vulkan"
#endif
  int win_id = -1; 
  void *nw   = nullptr; 
  uint32_t win_w = width, win_h = height; 
  bool is_main;
  {
    std::lock_guard<std::mutex> lk(m_reg_mutex);
    is_main = m_records.empty();
  }
  if (is_main) { 
    /* 主窗口：沿用启动时宿主填的全局 native window */ 
    if (!g_ghost_ohos_native_window) { 
      LOGE("[GHOST_OHOS] main window: g_ghost_ohos_native_window == NULL"); 
      return nullptr; 
    } 

    win_id = kMainWindowId; 
    nw     = g_ghost_ohos_native_window; 
    win_w  = g_ghost_ohos_win_w ? g_ghost_ohos_win_w : width; 
    win_h  = g_ghost_ohos_win_h ? g_ghost_ohos_win_h : height; 

    /* 直接登记为 ready */ 
    std::lock_guard<std::mutex> lk(m_reg_mutex); 
    WindowRecord rec; 
    rec.id = win_id; 
    rec.native_window = nw; 
    rec.w = win_w; 
    rec.h = win_h; 
    rec.surface_ready = true; 
    m_records[win_id] = rec; 
  } 
  else { 
    /* 子窗口：请宿主创建，然后阻塞等待 surface */ 
    if (!m_request_create) { 
      LOGE("[GHOST_OHOS] SUB-WINDOW REQUESTED BUT m_request_create==nullptr "
         "(did ArkTS call registerSubWindowCallback?)");
      return nullptr; 
    } 
    
    win_id = allocateSubWindowId(width, height);
    if (win_id <= 0) return nullptr;
    LOGI("[GHOST_OHOS] calling host_request_create(id=%{public}d w=%{public}u h=%{public}u title=%{public}s)",
        win_id, width, height, title ? title : "(null)");
    m_request_create(win_id, int(width), int(height), title ? title : "Blender"); 
    LOGI("[GHOST_OHOS] waitForSurface(id=%{public}d, 5000ms)...", win_id);
    WindowRecord snapshot;
    if (!waitForSurface(win_id, 5000, snapshot)) {
      if (m_request_destroy) m_request_destroy(win_id);
      return nullptr;
    }
    nw = snapshot.native_window;
    win_w = snapshot.w;
    win_h = snapshot.h;
  }

  GHOST_WindowOHOS *window = new GHOST_WindowOHOS( 
      this, title, left, top, win_w, win_h, state, 
      gpuSettings.context_type, 
      (gpuSettings.flags & GHOST_gpuStereoVisual) != 0, 
      (gpuSettings.flags & GHOST_gpuDebugContext) != 0, 
      gpuSettings.preferred_device, 
      /*native_window=*/nw, 
      /*window_id=*/win_id); 

  if (!window->getValid()) { 
    LOGE("[GHOST_OHOS] window %{public}d not valid, cleaning up", win_id); 
    delete window; 
    std::lock_guard<std::mutex> lk(m_reg_mutex); 
    m_records.erase(win_id); 
    return nullptr; 
  } 

  bool attached = false;
  {
    std::lock_guard<std::mutex> lk(m_reg_mutex);
    auto it = m_records.find(win_id);
    if (it != m_records.end() && !it->second.closed) {
      if (it->second.pending_dpi) {
        window->setWindowDPIHint(it->second.pending_dpi);
        it->second.pending_dpi = 0;
      }
      it->second.ghost_window = window;
      attached = true;
    }
  }
  if (!attached) {
    delete window;  // Destructor may take m_reg_mutex.
    return nullptr;
  }

  m_windowManager->addWindow(window); 
  m_windowManager->setActiveWindow(window); 
  pushEvent(new GHOST_Event(getMilliSeconds(), GHOST_kEventWindowSize, window)); 

  return window; 
}

GHOST_IContext *GHOST_SystemOHOS::createOffscreenContext(GHOST_GPUSettings gpuSettings)
{
  const bool debug_context = (gpuSettings.flags & GHOST_gpuDebugContext) != 0;

  switch (gpuSettings.context_type) {
#ifdef WITH_VULKAN_BACKEND
    case GHOST_kDrawingContextTypeVulkan: {
      GHOST_Context *context = new GHOST_ContextVK(false,
                                                   GHOST_kVulkanPlatformOHOS,
                                                   /*window=*/nullptr,
                                                   /*display=*/nullptr,
                                                   nullptr,
                                                   nullptr,
                                                   nullptr,
                                                   1,
                                                   2,
                                                   debug_context,
                                                   gpuSettings.preferred_device);
      if (context->initializeDrawingContext()) {
        return context;
      }
      delete context;
      return nullptr;
    }
#endif
    default:
      return nullptr;
  }
}

GHOST_TSuccess GHOST_SystemOHOS::disposeContext(GHOST_IContext *context)
{
  delete context;
  return GHOST_kSuccess;
}

/* --- Event pump ---
 *
 * On OHOS we don't own the input event source (ArkUI/XComponent owns it).
 * Input events are expected to be pushed into the GHOST queue from the
 * NAPI/XComponent callback thread. Here we only:
 *   1) fire timers,
 *   2) flush dirty-window expose events.
 */

/* ─────────────────────────────────────────────────────────────
 *  Input queue — UI-thread producers
 * ───────────────────────────────────────────────────────────── */
 
/* ─────────────────────────────────────────────────────────────
 *  Input queue — render-thread consumer
 * ───────────────────────────────────────────────────────────── */
void GHOST_SystemOHOS::refreshInputState()
{
  uint32_t buttons = 0;
  m_modifierKeys.clear();
  for (const auto &entry : m_held) {
    buttons |= entry.second.buttons();
    for (GHOST_TKey key : entry.second.keys) updateModifierFromKey(true, key);
  }
  m_button_mask.store(buttons, std::memory_order_relaxed);
}

void GHOST_SystemOHOS::releaseInput(int id, GHOST_WindowOHOS *win, uint64_t time)
{
  auto it = m_held.find(id);
  if (it == m_held.end()) return;
  const HeldInput held = std::move(it->second);
  m_held.erase(it);
  refreshInputState();
  if (!win) return;  // Already disposed. Never forward to a different window.
  for (auto button : {GHOST_kButtonMaskLeft, GHOST_kButtonMaskMiddle, GHOST_kButtonMaskRight}) {
    if (held.buttons() & (1u << button)) {
      pushEvent(new GHOST_EventButton(time, GHOST_kEventButtonUp, win, button, GHOST_TABLET_DATA_NONE));
    }
  }
  for (GHOST_TKey key : held.keys) {
    pushEvent(new GHOST_EventKey(time, GHOST_kEventKeyUp, win, key, false));
  }
}

/* Key-only fallback for the US physical layout. Use the target window's held
 * keys in queue order so a later Shift release cannot change earlier text. */
static constexpr char ohos_ascii(GHOST_TKey key, bool shift)
{
  if (key >= GHOST_kKeyA && key <= GHOST_kKeyZ) {
    return char((shift ? 'A' : 'a') + (key - GHOST_kKeyA));
  }
  if (key >= GHOST_kKey0 && key <= GHOST_kKey9) {
    return (shift ? ")!@#$%^&*(" : "0123456789")[key - GHOST_kKey0];
  }
  if (key >= GHOST_kKeyNumpad0 && key <= GHOST_kKeyNumpad9) {
    return char('0' + (key - GHOST_kKeyNumpad0));
  }
  switch (key) {
    case GHOST_kKeySpace: return ' ';
    case GHOST_kKeyComma: return shift ? '<' : ',';
    case GHOST_kKeyPeriod: return shift ? '>' : '.';
    case GHOST_kKeyAccentGrave: return shift ? '~' : '\x60';
    case GHOST_kKeyMinus: return shift ? '_' : '-';
    case GHOST_kKeyEqual: return shift ? '+' : '=';
    case GHOST_kKeyLeftBracket: return shift ? '{' : '[';
    case GHOST_kKeyRightBracket: return shift ? '}' : ']';
    case GHOST_kKeyBackslash: return shift ? '|' : '\\';
    case GHOST_kKeySemicolon: return shift ? ':' : ';';
    case GHOST_kKeyQuote: return shift ? '"' : '\'';
    case GHOST_kKeySlash: return shift ? '?' : '/';
    case GHOST_kKeyNumpadPeriod: return '.';
    case GHOST_kKeyNumpadMinus: return '-';
    case GHOST_kKeyNumpadPlus: return '+';
    case GHOST_kKeyNumpadSlash: return '/';
    case GHOST_kKeyNumpadAsterisk: return '*';
    default: return '\0';
  }
}

bool GHOST_SystemOHOS::drainInputQueue()
{
  JZ54Merges merges;
  std::deque<QueuedInput> local;
  {
    std::lock_guard<std::mutex> lk(m_input_mutex);
    local.swap(m_input_queue);
    merges = jz54_merged;
    jz54_merged = {};
  }
  uint32_t retained = 0, dispatched = 0;
  uint64_t oldest = UINT64_MAX;
  const uint64_t drained_at = local.empty() ? 0 : getMilliSeconds();
  bool any = false;
  for (const QueuedInput &ev : local) {
    const bool motion = ev.kind == QueuedInput::CURSOR_MOVE ||
                        (ev.kind == QueuedInput::TOUCH && ev.phase == TOUCH_MOVE);
    if (motion && retained != UINT32_MAX) {
      ++retained;
    }
    GHOST_WindowOHOS *win = findGhostWindow(ev.window_id);
    if (!win) continue;
    auto cursor = [&]() {
      if (motion && dispatched != UINT32_MAX) {
        ++dispatched;
        oldest = std::min(oldest, ev.time_ms);
      }
      m_cursor_x.store(ev.x, std::memory_order_relaxed);
      m_cursor_y.store(ev.y, std::memory_order_relaxed);
      pushEvent(new GHOST_EventCursor(ev.time_ms, GHOST_kEventCursorMove, win,
                                      ev.x, ev.y, GHOST_TABLET_DATA_NONE));
      any = true;
    };
    switch (ev.kind) {
      case QueuedInput::WHEEL_UP:
      case QueuedInput::WHEEL_DOWN:
        cursor();
        pushEvent(new GHOST_EventWheel(ev.time_ms, win, GHOST_kEventWheelAxisVertical,
                                       ev.kind == QueuedInput::WHEEL_UP ? 1 : -1, ev.wheel_ctrl));
        break;
      case QueuedInput::CURSOR_MOVE:
        cursor();
        break;
      case QueuedInput::TOUCH:
      case QueuedInput::BUTTON_DOWN:
      case QueuedInput::BUTTON_UP: {
        HeldInput &held = m_held[ev.window_id];
        const uint32_t before = held.buttons();
        GHOST_TButton button = ev.button;
        if (ev.kind == QueuedInput::TOUCH) {
          if (ev.touch_id < 0) break;
          if (ev.phase == TOUCH_DOWN) {
            if (held.finger >= 0) break;
            held.finger = ev.touch_id;
          }
          else {
            if (held.finger != ev.touch_id) break;
            if (ev.phase == TOUCH_UP || ev.phase == TOUCH_CANCEL) held.finger = -1;
          }
          button = GHOST_kButtonMaskLeft;
        }
        else {
          const uint32_t bit = 1u << button;
          if (ev.kind == QueuedInput::BUTTON_DOWN) held.mouse |= bit;
          else if (held.mouse & bit) held.mouse &= ~bit;
          else break;
        }
        cursor();
        if (before != held.buttons()) {
          refreshInputState();
          const auto type = (held.buttons() & (1u << button)) ? GHOST_kEventButtonDown :
                                                                GHOST_kEventButtonUp;
          pushEvent(new GHOST_EventButton(ev.time_ms, type, win, button, GHOST_TABLET_DATA_NONE));
        }
        break;
      }
      case QueuedInput::KEY_DOWN:
      case QueuedInput::KEY_UP: {
        auto &keys = m_held[ev.window_id].keys;
        const bool down = ev.kind == QueuedInput::KEY_DOWN;
        const bool repeat = down && !keys.insert(ev.key).second;
        if (!down && keys.erase(ev.key) == 0) break;
        refreshInputState();
        char utf8[8] = {};
        if (down && !keys.count(GHOST_kKeyLeftControl) && !keys.count(GHOST_kKeyRightControl) &&
            !keys.count(GHOST_kKeyLeftAlt) && !keys.count(GHOST_kKeyRightAlt) &&
            !keys.count(GHOST_kKeyLeftOS) && !keys.count(GHOST_kKeyRightOS)) {
          const bool shift = keys.count(GHOST_kKeyLeftShift) || keys.count(GHOST_kKeyRightShift);
          utf8[0] = ev.utf8_char ? ev.utf8_char : ohos_ascii(ev.key, shift);
        }
        pushEvent(new GHOST_EventKey(ev.time_ms, down ? GHOST_kEventKeyDown : GHOST_kEventKeyUp,
                                     win, ev.key, repeat, utf8));
        any = true;
        break;
      }
      case QueuedInput::RESET:
      case QueuedInput::CLOSE:
        releaseInput(ev.window_id, win, ev.time_ms);
        if (ev.kind == QueuedInput::CLOSE)
          pushEvent(new GHOST_Event(ev.time_ms, GHOST_kEventWindowClose, win));
        any = true;
        break;
      case QueuedInput::WINDOW_DPI: {
        // A close can arrive after queuing but before this render-thread drain.
        {
          std::lock_guard<std::mutex> lock(m_reg_mutex);
          const auto it = m_records.find(ev.window_id);
          if (it == m_records.end() || it->second.closed || it->second.ghost_window != win) {
            break;
          }
        }
        if (win->setWindowDPIHint(ev.dpi_hint)) {
          pushEvent(new GHOST_Event(ev.time_ms, GHOST_kEventWindowDPIHintChanged, win));
          any = true;
        }
        break;
      }
      case QueuedInput::RESIZE: { 
        if (win->refreshDPIHint()) {
          pushEvent(new GHOST_Event(ev.time_ms, GHOST_kEventWindowDPIHintChanged, win));
        }
        win->notifyResize(ev.rw, ev.rh); 
#ifdef WITH_VULKAN_BACKEND
        GHOST_Context *ctx = win->getContext(); 
        if (ctx) static_cast<GHOST_ContextVK *>(ctx)->markSwapchainDirty(); 
#endif
        pushEvent(new GHOST_Event(ev.time_ms, GHOST_kEventWindowSize, win)); 
        any = true; 
        break; 
      } 
    } 
  } 
  if (retained || merges.count || merges.partial) {
    const uint64_t age = drained_at > oldest ? drained_at - oldest : 0;
    jinzhao_ohos_motion_drain(dispatched, merges.count,
                              uint32_t(std::min<uint64_t>(age, UINT32_MAX)),
                              merges.partial || retained != dispatched);
  }
  return any; 
}

bool GHOST_SystemOHOS::processEvents(bool waitForEvent)
{
  bool any = false;

  /* 0) Drain pending surface resize from the UI thread. */
  if (m_has_pending_resize.exchange(false, std::memory_order_acquire)) {
    const uint32_t w = m_pending_resize_w.load(std::memory_order_relaxed);
    const uint32_t h = m_pending_resize_h.load(std::memory_order_relaxed);
    LOGI("[GHOST_OHOS] drain resize %{public}ux%{public}u", w, h);
    notifySurfaceResized(w, h);   /* already pushes GHOST_kEventWindowSize */
    any = true;
  }

  /* 1) Drain whatever the UI thread has posted since last pump. */
  if (drainInputQueue()) any = true;

  GHOST_TimerManager *timerMgr = getTimerManager();

  /* 2) Block briefly only if we truly have nothing to do. */
  if (waitForEvent && !any && m_dirty_windows.empty()) {
    uint64_t next = timerMgr->nextFireTime();
    uint64_t now = getMilliSeconds();
    uint64_t sleepMs = 16;
    if (next != GHOST_kFireTimeNever && next > now) {
      sleepMs = std::min<uint64_t>(next - now, 32);
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(sleepMs));
    if (drainInputQueue()) any = true;
  }

  /* 3) Timers + expose. */
  if (timerMgr->fireTimers(getMilliSeconds())) any = true;
  if (generateWindowExposeEvents()) any = true;
  return any;
}

bool GHOST_SystemOHOS::generateWindowExposeEvents()
{
  bool any = false;
  for (GHOST_WindowOHOS *w : m_dirty_windows) {
    pushEvent(new GHOST_Event(getMilliSeconds(), GHOST_kEventWindowUpdate, w));
    any = true;
  }
  m_dirty_windows.clear();
  return any;
}

void GHOST_SystemOHOS::addDirtyWindow(GHOST_WindowOHOS *window)
{
  if (window) {
    m_dirty_windows.push_back(window);
  }
}

void GHOST_SystemOHOS::notifySurfaceResized(uint32_t width, uint32_t height)
{
  g_ghost_ohos_win_w = width;
  g_ghost_ohos_win_h = height;

  if (!m_windowManager) {
    return;
  }
  for (GHOST_IWindow *iw : m_windowManager->getWindows()) {
    GHOST_WindowOHOS *w = static_cast<GHOST_WindowOHOS *>(iw);
    w->notifyResize(width, height);
    
    /* 标记 context 需要重建 swapchain */
#ifdef WITH_VULKAN_BACKEND
    GHOST_Context *ctx = w->getContext();
    if (ctx) {
      static_cast<GHOST_ContextVK *>(ctx)->markSwapchainDirty();
    }
    
#endif
    pushEvent(new GHOST_Event(getMilliSeconds(), GHOST_kEventWindowSize, w));
  }
}


/* ─────────────────────────────────────────────────────────────
 *  Input state queries — now backed by atomics
 * ───────────────────────────────────────────────────────────── */
GHOST_TSuccess GHOST_SystemOHOS::getCursorPosition(int32_t &x, int32_t &y) const
{
  x = m_cursor_x.load(std::memory_order_relaxed);
  y = m_cursor_y.load(std::memory_order_relaxed);
  return GHOST_kSuccess;
}
GHOST_TSuccess GHOST_SystemOHOS::setCursorPosition(int32_t, int32_t)
{
  /* OHOS has no way to warp the cursor; CapabilityCursorWarp is already disabled. */
  return GHOST_kSuccess;
}
GHOST_TSuccess GHOST_SystemOHOS::getPixelAtCursor(float r_color[3]) const
{
  r_color[0] = r_color[1] = r_color[2] = 0.0f;
  return GHOST_kFailure;
}
GHOST_TSuccess GHOST_SystemOHOS::getModifierKeys(GHOST_ModifierKeys &keys) const
{
  // keys = GHOST_ModifierKeys();  /* No keyboard yet. */
  keys = m_modifierKeys;
  return GHOST_kSuccess;
}
GHOST_TSuccess GHOST_SystemOHOS::getButtons(GHOST_Buttons &buttons) const
{
  const uint32_t m = m_button_mask.load(std::memory_order_relaxed);
  buttons = GHOST_Buttons();
  buttons.set(GHOST_kButtonMaskLeft,   (m & (1u << GHOST_kButtonMaskLeft))   != 0);
  buttons.set(GHOST_kButtonMaskMiddle, (m & (1u << GHOST_kButtonMaskMiddle)) != 0);
  buttons.set(GHOST_kButtonMaskRight,  (m & (1u << GHOST_kButtonMaskRight))  != 0);
  return GHOST_kSuccess;
}
GHOST_TCapabilityFlag GHOST_SystemOHOS::getCapabilities() const
{
  return GHOST_TCapabilityFlag(GHOST_CAPABILITY_FLAG_ALL &
                               ~(GHOST_kCapabilityClipboardImages |
                                 GHOST_kCapabilityInputIME |
                                 GHOST_kCapabilityWindowDecorationStyles |
                                 GHOST_kCapabilityCursorWarp |
                                 GHOST_kCapabilityGPUReadFrontBuffer |
                                 GHOST_kCapabilityDesktopSample));
}

/* --- Clipboard stubs (all stubs for now) --- */

char *GHOST_SystemOHOS::getClipboard(bool /*selection*/) const
{
  return nullptr;
}

void GHOST_SystemOHOS::putClipboard(const char * /*buffer*/, bool /*selection*/) const {}

/* --- Dialog stub --- */

GHOST_TSuccess GHOST_SystemOHOS::showMessageBox(const char *title,
                                                const char *message,
                                                const char * /*help_label*/,
                                                const char * /*continue_label*/,
                                                const char * /*link*/,
                                                GHOST_DialogOptions /*dialog_options*/) const
{
  fprintf(stderr, "[GHOST_OHOS MessageBox] %s: %s\n", title ? title : "", message ? message : "");
  return GHOST_kSuccess;
}

/* ─────────────────────────────────────────────────────────────
 *  C bridge exported from libblender.so
 *  The host (napi_init.cpp) calls these from the XComponent
 *  callback thread. Keep this ABI stable — the host uses dlsym.
 *
 *  kind:
 *     0 = mouse move
 *     1 = mouse button down     (button: 0=left 1=middle 2=right)
 *     2 = mouse button up
 *     10 = touch down
 *     11 = touch move
 *     12 = touch up
 *     13 = touch cancel
 *  For touch events, 'button' carries the touch id.
 * ───────────────────────────────────────────────────────────── */
#include "GHOST_ISystem.hh"
static inline GHOST_SystemOHOS *ohos_system()
{
  GHOST_ISystem *s = GHOST_ISystem::getSystem();
  return s ? static_cast<GHOST_SystemOHOS *>(s) : nullptr;
}
/* One OHOS GHOST system and one WM consumer. The queue, waiting flag and
 * predicate are all protected by that system's m_input_mutex. No callback is
 * invoked under the lock. Never depend on a notification being remembered. */
namespace {
std::condition_variable jz_input_ready;
bool jz_idle_waiting = false;

void jz_enqueue_input_locked(GHOST_SystemOHOS &sys, const GHOST_SystemOHOS::QueuedInput &event)
{
  sys.m_input_queue.push_back(event);
  if (jz_idle_waiting && sys.m_input_queue.size() == 1) {
    jz_input_ready.notify_one();
  }
}
}  // namespace

extern "C" __attribute__((visibility("hidden"))) bool jinzhao_ohos_idle_wait(int budget_us)
{
  const char *backend = GHOST_ISystem::getSystemBackend();
  if (!backend || std::strcmp(backend, "OHOS") != 0) {
    return false;
  }
  GHOST_SystemOHOS *sys = ohos_system();
  if (!sys) {
    return false;
  }
  if (budget_us <= 0) {
    return true;
  }
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::microseconds(budget_us);
  std::unique_lock<std::mutex> lock(sys->m_input_mutex);
  jz_idle_waiting = true;
  jz_input_ready.wait_until(lock, deadline, [sys] { return !sys->m_input_queue.empty(); });
  jz_idle_waiting = false;
  return true;
}

extern "C" __attribute__((visibility("default")))
void Blender_OnPointerEvent(int kind, int button, float fx, float fy)
{
  Blender_OnPointerEventW(GHOST_SystemOHOS::kMainWindowId, kind, button, fx, fy);
}

bool GHOST_SystemOHOS::getSystemDir(int /*version*/, char *dir, int dirlen) const
{
    const char *ss = getenv("BLENDER_SYSTEM_SCRIPTS");
    if (ss && ss[0]) {
        strncpy(dir, ss, dirlen - 1);
        dir[dirlen - 1] = '\0';
    LOGI("[debug] %{public}s:%{public}d [%{public}s]", __FILE__, __LINE__, dir);
        return true;
    }
    return false;
}

const char *GHOST_SystemOHOS::getSystemDir(int /*version*/, const char * /*versionstr*/) const
{
    LOGI("[debug] %{public}s:%{public}d", __FILE__, __LINE__);
    const char *ss = std::getenv("BLENDER_OHOS_ROOT");
    if (ss && ss[0]) {
        return ss;
    }
    return nullptr;
}

const char *GHOST_SystemOHOS::getUserDir(int /*version*/, const char * /*versionstr*/) const
{
    LOGI("[debug] %{public}s:%{public}d", __FILE__, __LINE__);
    const char *ss = std::getenv("BLENDER_OHOS_ROOT");
    if (ss && ss[0]) {
        return ss;
    }
    return nullptr;
}

const char *GHOST_SystemOHOS::getBinaryDir() const
{
    return nullptr;
}

extern "C" __attribute__((visibility("default")))
void Blender_OnSurfaceResize(uint32_t w, uint32_t h)
{
  GHOST_SystemOHOS *sys = ohos_system();
  if (!sys) return;
  sys->postSurfaceResized(w, h);
}

/* OHOS KeyCode → GHOST_TKey 映射表 */
static constexpr GHOST_TKey ohos_keycode_to_ghost(int keyCode)
{
  /* HarmonyOS KeyCode, 实测验证:
   * A=2017, Space=2050, LShift=2047, LCtrl=2072,
   * Enter=2054, Esc=2070, Tab=2049, Delete=2071 */

  /* 字母 A-Z = 2017-2042 */
  if (keyCode >= 2017 && keyCode <= 2042) {
    return (GHOST_TKey)(GHOST_kKeyA + (keyCode - 2017));
  }
  /* 数字 0-9 = 2000-2009 */
  if (keyCode >= 2000 && keyCode <= 2009) {
    return (GHOST_TKey)(GHOST_kKey0 + (keyCode - 2000));
  }

  if (keyCode >= 2090 && keyCode <= 2101) {
    return GHOST_TKey(GHOST_kKeyF1 + (keyCode - 2090));
  }
  if (keyCode >= 2103 && keyCode <= 2112) {
    return GHOST_TKey(GHOST_kKeyNumpad0 + (keyCode - 2103));
  }

  switch (keyCode) {
    /* 方向键 */
    case 2012: return GHOST_kKeyUpArrow;     /* KEYCODE_DPAD_UP */
    case 2013: return GHOST_kKeyDownArrow;   /* KEYCODE_DPAD_DOWN */
    case 2014: return GHOST_kKeyLeftArrow;   /* KEYCODE_DPAD_LEFT */
    case 2015: return GHOST_kKeyRightArrow;  /* KEYCODE_DPAD_RIGHT */

    /* 标点 */
    case 2043: return GHOST_kKeyComma;       /* , */
    case 2044: return GHOST_kKeyPeriod;      /* . */
    case 2056: return GHOST_kKeyAccentGrave; /* ` */
    case 2057: return GHOST_kKeyMinus;       /* - */
    case 2058: return GHOST_kKeyEqual;       /* = */
    case 2059: return GHOST_kKeyLeftBracket; /* [ */
    case 2060: return GHOST_kKeyRightBracket;/* ] */
    case 2061: return GHOST_kKeyBackslash;   /* \ */
    case 2062: return GHOST_kKeySemicolon;   /* ; */
    case 2063: return GHOST_kKeyQuote;       /* ' */
    case 2064: return GHOST_kKeySlash;       /* / */

    /* 修饰键 */
    case 2045: return GHOST_kKeyLeftAlt;     /* KEYCODE_ALT_LEFT */
    case 2046: return GHOST_kKeyRightAlt;    /* KEYCODE_ALT_RIGHT */
    case 2047: return GHOST_kKeyLeftShift;   /* KEYCODE_SHIFT_LEFT ✓实测 */
    case 2048: return GHOST_kKeyRightShift;  /* KEYCODE_SHIFT_RIGHT */
    case 2072: return GHOST_kKeyLeftControl; /* KEYCODE_CTRL_LEFT ✓实测 */
    case 2073: return GHOST_kKeyRightControl;/* KEYCODE_CTRL_RIGHT */
    case 2076: return GHOST_kKeyLeftOS;      /* KEYCODE_META_LEFT */
    case 2077: return GHOST_kKeyRightOS;     /* KEYCODE_META_RIGHT */
    case 2074: return GHOST_kKeyCapsLock;    /* KEYCODE_CAPS_LOCK */

    /* 控制键 */
    case 2049: return GHOST_kKeyTab;         /* ✓实测 */
    case 2050: return GHOST_kKeySpace;       /* ✓实测 */
    case 2054: return GHOST_kKeyEnter;       /* ✓实测 */
    case 2055: return GHOST_kKeyBackSpace;   /* KEYCODE_DEL (Backspace) */
    case 2070: return GHOST_kKeyEsc;         /* ✓实测 */
    case 2071: return GHOST_kKeyDelete;      /* ✓实测 (Forward Delete) */

    /* 导航键 */
    case 2081: return GHOST_kKeyHome;
    case 2082: return GHOST_kKeyEnd;
    case 2083: return GHOST_kKeyInsert;
    case 2068: return GHOST_kKeyUpPage;
    case 2069: return GHOST_kKeyDownPage;

    /* OHOS KEYCODE_F1..F12 and KEYCODE_NUMPAD_0..9 are contiguous. */
    case 2102: return GHOST_kKeyNumLock;
    case 2113: return GHOST_kKeyNumpadSlash;
    case 2114: return GHOST_kKeyNumpadAsterisk;
    case 2115: return GHOST_kKeyNumpadMinus;
    case 2116: return GHOST_kKeyNumpadPlus;
    case 2117:
    case 2118: return GHOST_kKeyNumpadPeriod;
    case 2119: return GHOST_kKeyNumpadEnter;
    case 2120: return GHOST_kKeyEqual;

    default: return GHOST_kKeyUnknown;
  }
}

/* 更新 modifier 状态 */
void GHOST_SystemOHOS::updateModifierFromKey(bool pressed, GHOST_TKey key)
{
  /* 修复：这里必须是 GHOST_TModifierKey */
  GHOST_TModifierKey mod;
  switch (key) {
    case GHOST_kKeyLeftShift: mod = GHOST_kModifierKeyLeftShift; break;
    case GHOST_kKeyRightShift: mod = GHOST_kModifierKeyRightShift; break;
    case GHOST_kKeyLeftControl: mod = GHOST_kModifierKeyLeftControl; break;
    case GHOST_kKeyRightControl: mod = GHOST_kModifierKeyRightControl; break;
    case GHOST_kKeyLeftAlt: mod = GHOST_kModifierKeyLeftAlt; break;
    case GHOST_kKeyRightAlt: mod = GHOST_kModifierKeyRightAlt; break;
    case GHOST_kKeyLeftOS: mod = GHOST_kModifierKeyLeftOS; break;
    case GHOST_kKeyRightOS: mod = GHOST_kModifierKeyRightOS; break;
    default: return;
  }
  m_modifierKeys.set(mod, pressed);
}

extern "C" __attribute__((visibility("default")))
void Blender_OnKeyEvent(int action, int keyCode, int metaState)
{
  (void)metaState;  /* TODO: 后续可用来同步 modifier 状态 */

  GHOST_SystemOHOS *sys = ohos_system();
  if (!sys) return;

  /* action: 1=down, 0=up (与 OHOS KeyAction 一致) */
  bool pressed = (action == 1);
  GHOST_TKey ghost_key = ohos_keycode_to_ghost(keyCode);

  if (ghost_key == GHOST_kKeyUnknown) {
    LOGI("[Key] unmapped keyCode=%{public}d action=%{public}d", keyCode, action);
    return;
  }

  LOGI("[Key] action=%{public}d keyCode=%{public}d -> ghost_key=%{public}d",
       action, keyCode, (int)ghost_key);

  sys->postKeyEvent(pressed, ghost_key, 0);
}

// 新增子窗口注册/查询/等待方法:

int GHOST_SystemOHOS::allocateSubWindowId(uint32_t w, uint32_t h) 
{ 
  std::lock_guard<std::mutex> lk(m_reg_mutex); 
  // A late ArkUI callback from a retired GHOST system must not match a new child.
  static std::atomic<uint64_t> next_id{1};
  const uint64_t serial = next_id.fetch_add(1, std::memory_order_relaxed);
  if (serial > INT_MAX) return -1;
  const int id = int(serial);
  WindowRecord rec; 
  rec.id = id; 
  rec.w  = w; 
  rec.h  = h; 
  rec.surface_ready = false; 
  m_records[id] = rec; 
  return id; 
} 

bool GHOST_SystemOHOS::waitForSurface(int id, int timeout_ms, WindowRecord &snapshot)
{
  std::unique_lock<std::mutex> lk(m_reg_mutex);
  const bool signaled = m_reg_cv.wait_for(lk, std::chrono::milliseconds(timeout_ms), [&]() {
    auto it = m_records.find(id);
    return it == m_records.end() || it->second.surface_ready || it->second.closed;
  });
  auto it = m_records.find(id);
  if (!signaled || it == m_records.end() || it->second.closed) {
    m_records.erase(id);
    return false;
  }
  snapshot = it->second;
  return true;
}

void GHOST_SystemOHOS::onSubWindowSurfaceReady(int id, void *nw, uint32_t w, uint32_t h)
{
  if (id <= 0 || !nw || !w || !h) return;
  {
    std::lock_guard<std::mutex> lk(m_reg_mutex);
    auto it = m_records.find(id);
    if (it == m_records.end() || it->second.closed || it->second.surface_ready) return;
    it->second.native_window = nw;
    it->second.w = w;
    it->second.h = h;
    it->second.surface_ready = true;
  }
  m_reg_cv.notify_all();
}

void GHOST_SystemOHOS::onSubWindowClosed(int id)
{
  if (id <= 0) return;
  bool attached;
  {
    std::lock_guard<std::mutex> lk(m_reg_mutex);
    auto it = m_records.find(id);
    if (it == m_records.end() || it->second.closed) return;
    it->second.closed = true;
    it->second.native_window = nullptr;
    attached = it->second.ghost_window != nullptr;
  }
  m_reg_cv.notify_all();
  if (attached) {
    // Only the render thread may resolve a GHOST window pointer and push events.
    QueuedInput q{};
    q.kind = QueuedInput::CLOSE;
    q.window_id = id;
    q.time_ms = getMilliSeconds();
    std::lock_guard<std::mutex> lk(m_input_mutex);
    jz_enqueue_input_locked(*this, q);
  }
}

int GHOST_SystemOHOS::findWindowIdByNativeWindow(void *nw) const
{ 
  std::lock_guard<std::mutex> lk(m_reg_mutex); 
  for (const auto &kv : m_records) { 
    if (kv.second.native_window == nw) return kv.first; 
  } 
  return -1; 
}

// 改造事件入口 — 全部带 window_id 版

void GHOST_SystemOHOS::postCursorMoveForId(int window_id, int32_t x, int32_t y) 
{ 
  QueuedInput q{}; 
  q.kind = QueuedInput::CURSOR_MOVE; 
  q.window_id = window_id; 
  q.x = x; q.y = y; 
  q.time_ms = getMilliSeconds(); 
  std::lock_guard<std::mutex> lk(m_input_mutex); 
  if (!m_input_queue.empty() 
      && m_input_queue.back().kind == QueuedInput::CURSOR_MOVE
      && m_input_queue.back().window_id == window_id) { 
    jz54_merged.note();
    m_input_queue.back() = q; 
  } else { 
    jz_enqueue_input_locked(*this, q); 
  } 
} 

void GHOST_SystemOHOS::postWheelForId(int window_id, int32_t x, int32_t y, bool up, int ctrl_tag)
{
  QueuedInput q{};
  q.wheel_ctrl = ctrl_tag == 0x435401 ? 2 : ctrl_tag == 0x435400 ? 1 : 0;
  q.kind = up ? QueuedInput::WHEEL_UP : QueuedInput::WHEEL_DOWN;
  q.window_id = window_id;
  q.x = x;
  q.y = y;
  q.time_ms = getMilliSeconds();
  std::lock_guard<std::mutex> lk(m_input_mutex);
  jz_enqueue_input_locked(*this, q);
}

void GHOST_SystemOHOS::postButtonEventForId(int window_id, bool pressed, 
                                            GHOST_TButton button, int32_t x, int32_t y) 
{ 
  if (button != GHOST_kButtonMaskLeft && button != GHOST_kButtonMaskMiddle &&
      button != GHOST_kButtonMaskRight) return;
  QueuedInput q{};
  q.kind = pressed ? QueuedInput::BUTTON_DOWN : QueuedInput::BUTTON_UP;
  q.window_id = window_id;
  q.button = button;
  q.x = x;
  q.y = y;
  q.time_ms = getMilliSeconds();
  std::lock_guard<std::mutex> lk(m_input_mutex);
  jz_enqueue_input_locked(*this, q);
}

void GHOST_SystemOHOS::postTouchEventForId(int window_id, TouchPhase phase,
                                           int32_t touch_id, int32_t x, int32_t y)
{
  QueuedInput q{};
  q.kind = QueuedInput::TOUCH;
  q.window_id = window_id;
  q.phase = phase;
  q.touch_id = touch_id;
  q.x = x;
  q.y = y;
  q.time_ms = getMilliSeconds();
  std::lock_guard<std::mutex> lk(m_input_mutex);
  if (!m_input_queue.empty() && phase == TOUCH_MOVE) {
    auto &prev = m_input_queue.back();
    if (prev.kind == q.kind && prev.window_id == window_id && prev.phase == phase &&
        prev.touch_id == touch_id) {
      jz54_merged.note();
      prev = q;
      return;
    }
  }
  jz_enqueue_input_locked(*this, q);
}

void GHOST_SystemOHOS::postFocusLost(int id)
{
  QueuedInput q{};
  q.kind = QueuedInput::RESET;
  q.window_id = id;
  q.time_ms = getMilliSeconds();
  std::lock_guard<std::mutex> lk(m_input_mutex);
  jz_enqueue_input_locked(*this, q);
}

extern "C" __attribute__((visibility("default")))
void Blender_OnFocusLost(int window_id)
{
  auto *sys = ohos_system();
  if (sys) sys->postFocusLost(window_id);
}

void GHOST_SystemOHOS::postKeyEventForId(int window_id, bool pressed, 
                                         GHOST_TKey key, char utf8_char) 
{
  QueuedInput q{}; 
  q.kind = pressed ? QueuedInput::KEY_DOWN : QueuedInput::KEY_UP; 
  q.window_id = window_id; 
  q.key = key; 
  q.utf8_char = utf8_char; 
  q.time_ms = getMilliSeconds(); 
  std::lock_guard<std::mutex> lk(m_input_mutex); 
  jz_enqueue_input_locked(*this, q); 
} 

bool GHOST_SystemOHOS::postWindowDPIHint(int id, void *native_window, int dpi)
{
  if (id < 0 || !native_window || (dpi != 0 && (dpi < 96 || dpi > 384))) {
    return false;
  }
  QueuedInput q{};
  q.kind = QueuedInput::WINDOW_DPI;
  q.window_id = id;
  q.dpi_hint = uint16_t(dpi);
  q.time_ms = getMilliSeconds();

  // Serialize enqueue with record retirement. drainInputQueue releases
  // m_input_mutex before resolving windows, never taking the reverse order.
  std::lock_guard<std::mutex> registry(m_reg_mutex);
  const auto it = m_records.find(id);
  if (it == m_records.end() || it->second.closed || !it->second.surface_ready ||
      it->second.native_window != native_window)
  {
    return false;
  }
  if (!it->second.ghost_window) {
    it->second.pending_dpi = q.dpi_hint;
    return true;
  }
  std::lock_guard<std::mutex> input(m_input_mutex);
  if (!m_input_queue.empty() && m_input_queue.back().kind == QueuedInput::WINDOW_DPI &&
      m_input_queue.back().window_id == id)
  {
    m_input_queue.back() = q;
  }
  else {
    jz_enqueue_input_locked(*this, q);
  }
  return true;
}

void GHOST_SystemOHOS::postSurfaceResizedForId(int window_id, uint32_t w, uint32_t h) 
{ 
  QueuedInput q{}; 
  q.kind = QueuedInput::RESIZE; 
  q.window_id = window_id; 
  q.rw = w; q.rh = h; 
  q.time_ms = getMilliSeconds(); 
  std::lock_guard<std::mutex> lk(m_input_mutex); 
  /* Keep the most recent extent while the render thread is busy. Never
   * move a resize across input events or another window's size change. */
  if (!m_input_queue.empty() && m_input_queue.back().kind == QueuedInput::RESIZE &&
      m_input_queue.back().window_id == window_id)
  {
    m_input_queue.back() = q;
    return;
  }
  jz_enqueue_input_locked(*this, q); 
}

// 保留旧无 id 版作为兼容 shim(内部调 id=0):
void GHOST_SystemOHOS::postCursorMove(int32_t x, int32_t y) { 
  postCursorMoveForId(kMainWindowId, x, y); 
} 
void GHOST_SystemOHOS::postButtonEvent(bool p, GHOST_TButton b, int32_t x, int32_t y) { 
  postButtonEventForId(kMainWindowId, p, b, x, y); 
} 
void GHOST_SystemOHOS::postTouchEvent(TouchPhase ph, int32_t id, int32_t x, int32_t y) { 
  postTouchEventForId(kMainWindowId, ph, id, x, y); 
} 
void GHOST_SystemOHOS::postKeyEvent(bool p, GHOST_TKey k, char c) { 
  postKeyEventForId(kMainWindowId, p, k, c); 
} 
void GHOST_SystemOHOS::postSurfaceResized(uint32_t w, uint32_t h) { 
  postSurfaceResizedForId(kMainWindowId, w, h); 
}

// 改造 drainInputQueue,按 window_id 查目标 window:
// static GHOST_WindowOHOS *find_window_by_id_locked( GHOST_SystemOHOS *sys, int id) 
// { 
//   /* 通过 records 反查 */ 
//   std::lock_guard<std::mutex> lk(sys->m_reg_mutex);   /* 需要把 m_reg_mutex/m_records 放 public 或加 friend/getter */ 
//   auto it = sys->m_records.find(id); 
//   return (it == sys->m_records.end()) ? nullptr : it->second.ghost_window; 
// }

GHOST_WindowOHOS *GHOST_SystemOHOS::findGhostWindow(int id) const
{ 
  std::lock_guard<std::mutex> lk(m_reg_mutex); 
  auto it = m_records.find(id); 
  return (it == m_records.end()) ? nullptr : it->second.ghost_window; 
}

void GHOST_SystemOHOS::onGhostWindowDestroyed(int id)
{
  bool notify = false;
  {
    std::lock_guard<std::mutex> lk(m_reg_mutex);
    auto it = m_records.find(id);
    if (it != m_records.end()) {
      notify = id > 0 && !it->second.closed;
      auto *win = it->second.ghost_window;
      m_dirty_windows.erase(std::remove(m_dirty_windows.begin(), m_dirty_windows.end(), win),
                            m_dirty_windows.end());
      m_records.erase(it);
    }
  }
  {
    std::lock_guard<std::mutex> lk(m_input_mutex);
    const size_t jz54_before = m_input_queue.size();
    m_input_queue.erase(std::remove_if(m_input_queue.begin(), m_input_queue.end(),
                                      [id](const QueuedInput &ev) { return ev.window_id == id; }),
                        m_input_queue.end());
    if (jz54_before != m_input_queue.size()) {
      jz54_merged.partial = !m_input_queue.empty();
      if (m_input_queue.empty()) {
        jz54_merged = {};
      }
    }
  }
  releaseInput(id, nullptr, getMilliSeconds());
  if (notify && m_request_destroy) m_request_destroy(id);
}

// 新增导出 C API:
extern "C" __attribute__((visibility("default"))) 
void Blender_SetSubWindowHooks(void (*on_create)(int, int, int, const char *), 
                               void (*on_destroy)(int)) 
{ 
  auto *sys = ohos_system(); 
  if (sys) sys->setSubWindowHooks(on_create, on_destroy); 
} 

extern "C" __attribute__((visibility("default"))) 
void Blender_OnSubWindowSurfaceReady(int id, void *nw, uint32_t w, uint32_t h) 
{ 
  auto *sys = ohos_system(); 
  if (sys) sys->onSubWindowSurfaceReady(id, nw, w, h); 
} 

extern "C" __attribute__((visibility("default"))) 
void Blender_OnSubWindowClosed(int id) 
{ 
  auto *sys = ohos_system(); 
  if (sys) sys->onSubWindowClosed(id); 
} 

/* 带 window_id 的事件入口 */ 
extern "C" __attribute__((visibility("default"))) 
void Blender_OnPointerEventW(int window_id, int kind, int button, float fx, float fy) 
{ 
  auto *sys = ohos_system(); 
  if (!sys) return; 
  /* Preserve negative subpixel positions outside the client. A truncated
   * -0.5 would otherwise land on pixel zero during a border drag. */
  auto valid = [](float value) {
    return double(value) >= double(INT32_MIN) && double(value) <= double(INT32_MAX);
  };
  if (!valid(fx) || !valid(fy)) {
    /* Never leave a held drag behind if the surface lost its coordinates. */
    if (kind == 2 || kind == 12 || kind == 13) {
      sys->postFocusLost(window_id);
    }
    return;
  }
  auto pixel = [](float value) {
    const int32_t whole = int32_t(value);
    return whole - int32_t(value < float(whole));
  };
  const int32_t x = pixel(fx), y = pixel(fy); 
  auto mouse_btn = [](int b) { 
    switch (b) { case 1: return GHOST_kButtonMaskMiddle; 
                 case 2: return GHOST_kButtonMaskRight; 
                 default: return GHOST_kButtonMaskLeft; } 
  }; 

  switch (kind) { 
    case 0:  sys->postCursorMoveForId(window_id, x, y); break; 
    case 1:  sys->postButtonEventForId(window_id, true,  mouse_btn(button), x, y); break; 
    case 2:  sys->postButtonEventForId(window_id, false, mouse_btn(button), x, y); break; 
    case 3:
    case 4: sys->postWheelForId(window_id, x, y, kind == 3, button); break;
    case 10: sys->postTouchEventForId(window_id, GHOST_SystemOHOS::TOUCH_DOWN,   button, x, y); break; 
    case 11: sys->postTouchEventForId(window_id, GHOST_SystemOHOS::TOUCH_MOVE,   button, x, y); break; 
    case 12: sys->postTouchEventForId(window_id, GHOST_SystemOHOS::TOUCH_UP,     button, x, y); break; 
    case 13: sys->postTouchEventForId(window_id, GHOST_SystemOHOS::TOUCH_CANCEL, button, x, y); break; 
  } 
} 

extern "C" __attribute__((visibility("default"))) 
void Blender_OnKeyEventW(int window_id, int action, int keyCode, int /*metaState*/) 
{ 
  auto *sys = ohos_system(); 
  if (!sys) return; 
  GHOST_TKey k = ohos_keycode_to_ghost(keyCode); 
  if (k == GHOST_kKeyUnknown) return; 
  sys->postKeyEventForId(window_id, action == 1, k, 0); 
} 

extern "C" __attribute__((visibility("default"))) 
int Blender_OnWindowDpiHint(int window_id, void *native_window, int dpi)
{
  auto *sys = ohos_system();
  return sys && sys->postWindowDPIHint(window_id, native_window, dpi) ? 1 : 0;
}

extern "C" __attribute__((visibility("default")))
void Blender_OnSurfaceResizeW(int window_id, uint32_t w, uint32_t h) 
{ 
  auto *sys = ohos_system(); 
  if (sys) sys->postSurfaceResizedForId(window_id, w, h); 
}
