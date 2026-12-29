// entry/src/main/cpp/napi_init.cpp
#include "napi/native_api.h"
#include "runtime_paths.h"
#include <ace/xcomponent/native_interface_xcomponent.h>
#ifdef __OHOS__
#include <arkui/ui_input_event.h>
#include <cmath>
#endif
#include <native_window/external_window.h>
#include <vulkan/vulkan.h>       // ★ 用 Vulkan 替代 EGL/GLES
#include <hilog/log.h>
#include <dlfcn.h>
#include <string>
#include <thread>
#include <atomic>
#include <vector>
#include <cstring>
#include <cstdlib>
#include <chrono>
#include <mutex>
#include <condition_variable>
#include <unordered_map>
#include <unordered_set>
#include <climits>

#undef  LOG_TAG
#define LOG_TAG "Jinzhao3D_NAPI"
#define LOGI(f,...) OH_LOG_INFO (LOG_APP, f, ##__VA_ARGS__)
#define LOGE(f,...) OH_LOG_ERROR(LOG_APP, f, ##__VA_ARGS__)

// ─────────────── Blender SO API ───────────────
#include "blender_ohos_api.h"
using FnInit = decltype(&Blender_Init);
using FnStep = decltype(&Blender_Step);
using FnIsRun = decltype(&Blender_IsRunning);
using FnExit = decltype(&Blender_Exit);
using FnSetNativeWindow = decltype(&Blender_SetNativeWindow);
using FnOnPointerEvent = decltype(&Blender_OnPointerEvent);
using FnOnSurfaceResize = decltype(&Blender_OnSurfaceResize);
using FnOnKeyEvent = decltype(&Blender_OnKeyEvent);
using FnSetSubWindowHooks = decltype(&Blender_SetSubWindowHooks);
using FnOnSubSurfaceReady = decltype(&Blender_OnSubWindowSurfaceReady);
using FnOnFocusLost = decltype(&Blender_OnFocusLost);
using FnOnSubClosed = decltype(&Blender_OnSubWindowClosed);
using FnOnPointerW = decltype(&Blender_OnPointerEventW);
using FnOnKeyW = decltype(&Blender_OnKeyEventW);
using FnOnResizeW = decltype(&Blender_OnSurfaceResizeW);

struct BlenderAPI {
    void*             handle          = nullptr;
    FnInit            Init            = nullptr;
    FnStep            Step            = nullptr;
    FnIsRun           IsRun           = nullptr;
    FnExit            Exit            = nullptr;
    FnSetNativeWindow SetNativeWindow = nullptr;
    FnOnPointerEvent  OnPointerEvent  = nullptr;
    FnOnSurfaceResize OnSurfaceResize = nullptr;
    FnOnKeyEvent      OnKeyEvent      = nullptr;
} g_blender;

using FnDocumentHook = bool (*)(const char *, const char *);
using FnWindowCursorHook = void (*)(int, const void *, int);
static void host_window_cursor(int id, const void *window, int style);

struct BlenderAPI2 {
  void (*SetDocumentHook)(FnDocumentHook) = nullptr;
  void (*SetWindowCursorHook)(FnWindowCursorHook) = nullptr;
  FnSetSubWindowHooks SetSubWindowHooks = nullptr; 
  FnOnSubSurfaceReady OnSubSurfaceReady = nullptr; 
  FnOnFocusLost       OnFocusLost       = nullptr;
  FnOnSubClosed       OnSubClosed       = nullptr; 
  FnOnPointerW        OnPointerW        = nullptr; 
  FnOnKeyW            OnKeyW            = nullptr; 
  FnOnResizeW         OnResizeW         = nullptr; 
  int (*OnWindowDpiHint)(int, void *, int) = nullptr;
} g_blender2;

static bool LoadBlenderCore() {
    // The image codecs and Python are linked statically. The loader resolves
    // Vulkan, hilog, libc and libc++ through the core's DT_NEEDED entries.
    BlenderAPI api{};
    BlenderAPI2 extra{};
    api.handle = dlopen("libblender.so", RTLD_NOW | RTLD_GLOBAL);
    if (!api.handle) {
        const char *err = dlerror();
        LOGE("dlopen libblender.so failed: %{public}s", err ? err : "unknown");
        return false;
    }

    #define SYM(x, T, n) do { \
        api.x = (T)dlsym(api.handle, n); \
        if (!api.x) { LOGE("❌ dlsym %{public}s FAIL", n); dlclose(api.handle); return false; } \
        else { LOGI("✅ dlsym OK: %{public}s", n); } } while(0)

    SYM(Init,            FnInit,            "Blender_Init");
    SYM(Step,            FnStep,            "Blender_Step");
    SYM(IsRun,           FnIsRun,           "Blender_IsRunning");
    SYM(Exit,            FnExit,            "Blender_Exit");
    SYM(SetNativeWindow, FnSetNativeWindow, "Blender_SetNativeWindow");
    SYM(OnPointerEvent,  FnOnPointerEvent,  "Blender_OnPointerEvent");
    SYM(OnSurfaceResize, FnOnSurfaceResize, "Blender_OnSurfaceResize");
    SYM(OnKeyEvent,      FnOnKeyEvent,      "Blender_OnKeyEvent");
    #undef SYM
    
    #define SYM2(x, T, n) do { \
        extra.x = (T)dlsym(api.handle, n); \
        if (!extra.x) LOGE("dlsym %{public}s FAIL", n); \
        else LOGI("dlsym OK: %{public}s", n); } while(0)
    
    SYM2(SetSubWindowHooks, FnSetSubWindowHooks, "Blender_SetSubWindowHooks");
    SYM2(OnSubSurfaceReady, FnOnSubSurfaceReady, "Blender_OnSubWindowSurfaceReady");
    SYM2(OnFocusLost,       FnOnFocusLost,       "Blender_OnFocusLost");
    SYM2(OnSubClosed,       FnOnSubClosed,       "Blender_OnSubWindowClosed");
    SYM2(OnPointerW,        FnOnPointerW,        "Blender_OnPointerEventW");
    SYM2(OnKeyW,            FnOnKeyW,            "Blender_OnKeyEventW");
    SYM2(OnResizeW,         FnOnResizeW,         "Blender_OnSurfaceResizeW");
    extra.OnWindowDpiHint = reinterpret_cast<decltype(extra.OnWindowDpiHint)>(
        dlsym(api.handle, "Blender_OnWindowDpiHint"));
    extra.SetDocumentHook = reinterpret_cast<decltype(extra.SetDocumentHook)>(
        dlsym(api.handle, "Blender_SetDocumentHook"));
    extra.SetWindowCursorHook = reinterpret_cast<decltype(extra.SetWindowCursorHook)>(
        dlsym(api.handle, "Blender_SetWindowCursorHook"));
    #undef SYM2
    // Publish only after the required entry points have been resolved.
    g_blender = api;
    g_blender2 = extra;
    return true;
}

// ─────────────── 渲染上下文 ───────────────────────────────
struct RenderCtx {
    OHNativeWindow*   win = nullptr;
    uint32_t          w   = 0;
    uint32_t          h   = 0;
    std::atomic<bool> running{false};
    std::atomic<bool> inited {false};
    std::atomic<bool> first_step_complete{false};
} g_rc;

// --
static std::atomic<bool> g_hooks_installed{false};
static void try_install_subwindow_hooks(const char *from);

// ──────── datafiles 就绪信号 ──────────────────────────────
static std::atomic<bool> g_datafiles_ready{false};
static std::atomic<const char *> g_startup_error{nullptr};
static std::mutex g_config_lock;
static std::condition_variable g_runtime_changed;
static std::string g_files_dir;

static napi_value StartupError(napi_env env, napi_callback_info)
{
    const char *error = g_startup_error.load();
    napi_value result = nullptr;
    napi_create_string_utf8(env, error ? error : "", NAPI_AUTO_LENGTH, &result);
    return result;
}

static napi_value PrepareRuntime(napi_env env, napi_callback_info info)
{
    napi_value argv[1]{};
    size_t argc = 1, len = 0, copied = 0;
    if (napi_get_cb_info(env, info, &argc, argv, nullptr, nullptr) != napi_ok ||
        argc != 1 || napi_get_value_string_utf8(env, argv[0], nullptr, 0, &len) != napi_ok ||
        len == 0 || len > 900) {
        napi_throw_type_error(env, nullptr, "Expected filesDir");
        return nullptr;
    }
    std::string path(len + 1, '\0');
    if (napi_get_value_string_utf8(env, argv[0], path.data(), path.size(), &copied) != napi_ok ||
        copied != len) {
        napi_throw_error(env, nullptr, "Cannot read filesDir");
        return nullptr;
    }
    path.resize(len);
    std::lock_guard<std::mutex> lock(g_config_lock);
    std::string error;
    if (g_datafiles_ready.load()) {
        if (path != g_files_dir) error = "Cannot replace an active runtime";
    } else {
        error = ohos_runtime::configure(path);
        if (error.empty()) {
            g_files_dir = path;
            g_datafiles_ready.store(true);
            g_runtime_changed.notify_all();
        }
    }
    napi_value result = nullptr;
    napi_create_string_utf8(env, error.c_str(), error.size(), &result);
    return result;
}

static napi_value IsBlenderReady(napi_env env, napi_callback_info /*info*/) {
    napi_value result;
    napi_get_boolean(env, g_rc.running && g_rc.inited && g_rc.first_step_complete, &result);
    return result;
}

// ─────────────── 验证 Vulkan loader 可用 + 能看到 OHOS 扩展 ───────────────
static bool ProbeVulkan() {
    auto vkGetInstanceProcAddr_fn =
        (PFN_vkGetInstanceProcAddr)dlsym(RTLD_DEFAULT, "vkGetInstanceProcAddr");
    if (!vkGetInstanceProcAddr_fn) {
        LOGE("vkGetInstanceProcAddr not found (libvulkan.so missing?)");
        return false;
    }

    auto vkEnumerateInstanceExtensionProperties_fn =
        (PFN_vkEnumerateInstanceExtensionProperties)
        vkGetInstanceProcAddr_fn(nullptr, "vkEnumerateInstanceExtensionProperties");
    if (!vkEnumerateInstanceExtensionProperties_fn) {
        LOGE("vkEnumerateInstanceExtensionProperties FAIL");
        return false;
    }

    uint32_t cnt = 0;
    if (vkEnumerateInstanceExtensionProperties_fn(nullptr, &cnt, nullptr) != VK_SUCCESS || !cnt) return false;
    std::vector<VkExtensionProperties> props(cnt);
    if (vkEnumerateInstanceExtensionProperties_fn(nullptr, &cnt, props.data()) != VK_SUCCESS) return false;
    props.resize(cnt);

    bool hasSurface = false, hasOhosSurface = false;
    for (auto& p : props) {
        LOGI("  VK ext: %{public}s", p.extensionName);
        if (std::string(p.extensionName) == "VK_KHR_surface")  hasSurface = true;
        if (std::string(p.extensionName) == "VK_OHOS_surface") hasOhosSurface = true;
    }
    if (!hasSurface || !hasOhosSurface) {
        LOGE("Vulkan ext missing: KHR_surface=%d OHOS_surface=%d",
             hasSurface, hasOhosSurface);
        return false;
    }
    LOGI("Vulkan probe OK: KHR_surface + OHOS_surface present.");
    return true;
}

// ─────────────── 渲染线程 ───────────────
// Serialize XComponent callbacks and input with publication of a ready engine.
// Never hold this lock while joining a thread that may still be initializing.
struct Surface {
    OH_NativeXComponent *component;
    void *window;
    uint32_t width, height;
    double scroll_remainder = 0.0;
    unsigned mouse_down = 0;
    bool input_suspended = false;
    int dpi_ticket = 0;
    int applied_dpi = 0;
    // Guarded by g_surfaces_lock. Only the most recent shape matters.
    int cursor_requested = 0;
    int cursor_delivered = 0;
    bool cursor_inside = false;
    uint64_t cursor_ticket = 0;
#ifdef __OHOS__
    int scroll_ctrl_tag = 0;
    int32_t scroll_device = 0;
#endif
};
static std::mutex g_surfaces_lock;
static std::unordered_map<int, Surface> g_surfaces;
static std::mutex g_lifecycle;
static std::unordered_map<int, Surface> g_pending_surfaces;
// Only IDs requested by the running GHOST instance can attach a child surface.
static std::unordered_set<int> g_waiting_children;

static int component_id(OH_NativeXComponent *comp)
{
    char buf[128]{};
    uint64_t size = sizeof(buf) - 1;
    if (!comp || OH_NativeXComponent_GetXComponentId(comp, buf, &size) != 0 ||
        size >= sizeof(buf)) return -1;
    if (std::strcmp(buf, "blender_canvas") == 0) return 0;
    if (std::strncmp(buf, "blender_sub_", 12) != 0 || buf[12] < '1' || buf[12] > '9') return -1;
    int id = 0;
    for (const char *p = buf + 12; *p; ++p) {
        if (*p < '0' || *p > '9' || id > (INT_MAX - (*p - '0')) / 10) return -1;
        id = id * 10 + (*p - '0');
    }
    return id;
}

// The caller holds g_surfaces_lock. Unknown or retired surfaces never mean the main window.
static int active_id(OH_NativeXComponent *comp, void *window)
{
    for (const auto &entry : g_surfaces) {
        if (entry.second.component == comp && entry.second.window == window) return entry.first;
    }
    return -1;
}

static bool input_ready(int id)
{
    return g_rc.running && g_rc.inited && g_surfaces.count(id) != 0;
}

// Separate input visibility from engine lifetime. A hidden main surface can
// still have a live child, and must continue to process its lifecycle events.
static bool accepts_input(int id)
{
    return input_ready(id) && !g_surfaces.at(id).input_suspended;
}

static void cursor_inside_locked(int id, Surface &surface, bool inside);

// Called under g_surfaces_lock, for the target surface only.
static void reset_input(int id)
{
    auto &surface = g_surfaces.at(id);
    cursor_inside_locked(id, surface, false);
    surface.mouse_down = 0;
    surface.scroll_remainder = 0;
    if (input_ready(id) && g_blender2.OnFocusLost) g_blender2.OnFocusLost(id);
}

static void send_resize(int id, uint32_t w, uint32_t h)
{
    if (g_blender2.OnResizeW) g_blender2.OnResizeW(id, w, h);
    else if (id == 0 && g_blender.OnSurfaceResize) g_blender.OnSurfaceResize(w, h);
}

// All watcher state belongs to the same lock as the surface registry.
// Watches precede XComponent creation. Never identify a stage by a pointer alone.
struct WindowDpiWatch {
    int ticket;
    int requested = 0;
};
static std::unordered_map<int, WindowDpiWatch> g_dpi_watches;
static int g_last_dpi_ticket = 0;

static void apply_window_dpi(int id, bool resizing = false)
{
    if (!accepts_input(id)) return;
    const auto it = g_dpi_watches.find(id);
    if (it == g_dpi_watches.end()) return;
    auto &surface = g_surfaces.at(id);
    const int dpi = it->second.requested;
    if (surface.dpi_ticket != it->second.ticket || !dpi || surface.applied_dpi == dpi) return;
    if (g_blender2.OnWindowDpiHint) {
        if (!g_blender2.OnWindowDpiHint(id, surface.window, dpi)) return;
    }
    else if (!resizing) {
        // Legacy cores re-query the default display on a resize.
        send_resize(id, surface.width, surface.height);
    }
    surface.applied_dpi = dpi;
}

static napi_value BeginWindowDpi(napi_env env, napi_callback_info info)
{
    size_t count = 1;
    napi_value argv[1]{}, result = nullptr;
    int32_t id = -1;
    if (napi_get_cb_info(env, info, &count, argv, nullptr, nullptr) != napi_ok || count != 1 ||
        napi_get_value_int32(env, argv[0], &id) != napi_ok || id < 0) return nullptr;
    int ticket = 0;
    {
        std::lock_guard<std::mutex> lock(g_surfaces_lock);
        if (g_last_dpi_ticket < INT_MAX && (id == 0 || g_waiting_children.count(id))) {
            ticket = ++g_last_dpi_ticket;
            g_dpi_watches[id] = WindowDpiWatch{ticket};
        }
    }
    return napi_create_int32(env, ticket, &result) == napi_ok ? result : nullptr;
}

// A zero value retires the subscription, not the window itself.
static napi_value SetWindowDpi(napi_env env, napi_callback_info info)
{
    size_t count = 3;
    napi_value argv[3]{};
    int32_t fields[3]{};
    if (napi_get_cb_info(env, info, &count, argv, nullptr, nullptr) != napi_ok || count != 3) return nullptr;
    for (size_t i = 0; i < count; ++i) {
        if (napi_get_value_int32(env, argv[i], &fields[i]) != napi_ok) return nullptr;
    }
    const auto [id, ticket, dpi] = fields;
    if (dpi && (dpi < 96 || dpi > 384)) return nullptr;
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    auto it = g_dpi_watches.find(id);
    if (it == g_dpi_watches.end() || it->second.ticket != ticket) return nullptr;
    if (!dpi) {
        g_dpi_watches.erase(it);
        return nullptr;
    }
    it->second.requested = dpi;
    apply_window_dpi(id);
    return nullptr;
}

// Called under g_surfaces_lock on UI callbacks. The last positive size alone
// is not sufficient evidence that a zero-sized surface is usable again.
static bool resume_for_input(int id)
{
    if (!input_ready(id)) return false;
    auto &surface = g_surfaces.at(id);
    if (!surface.input_suspended) return true;
    uint64_t w = 0, h = 0;
    if (OH_NativeXComponent_GetXComponentSize(surface.component, surface.window, &w, &h) != 0 ||
        !w || !h || w > INT_MAX || h > INT_MAX) return false;
    surface.width = uint32_t(w);
    surface.height = uint32_t(h);
    surface.input_suspended = false;
    // Even an unchanged size must refresh GHOST's cached DPI before the input.
    apply_window_dpi(id, true);
    send_resize(id, surface.width, surface.height);
    return true;
}

static void OnAnyFocus(OH_NativeXComponent *comp, void *window)
{
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    const int id = active_id(comp, window);
    if (resume_for_input(id)) apply_window_dpi(id);
}

static std::thread g_renderThread;

// A surface destroyed during startup has already requested a clean stop.
// Do not publish an error from the cancelled launch to the next page.
static void fail_startup(const char *error)
{
    if (g_rc.running.exchange(false)) g_startup_error.store(error);
}

static bool wait_for_runtime(std::chrono::milliseconds timeout)
{
    std::unique_lock<std::mutex> lock(g_config_lock);
    if (!g_runtime_changed.wait_for(lock, timeout, []{
            return g_datafiles_ready.load() || !g_rc.running.load();
        })) {
        fail_startup("等待资源超时，请检查应用资源。");
        LOGE("RenderThread: datafiles wait timeout. Initialization cancelled.");
        return false;
    }
    return g_rc.running.load();
}

static void RenderThreadMain() {
    LOGI(">>> RenderThread enter (Vulkan manual management)");

    if (!ProbeVulkan()) {
        fail_startup("Vulkan 不可用，请检查驱动和 OHOS 窗口扩展。");
        LOGE("Vulkan not usable on this device.");
        return;
    }
    
    // ★ 等待 ArkTS 通知 datafiles 已就绪（最多等 120s）
    if (!wait_for_runtime(std::chrono::seconds(120))) return;
    LOGI("RenderThread: datafiles ready, proceeding to Init.");

    if (!g_rc.running || !g_rc.win) return;
    g_blender.SetNativeWindow(g_rc.win, g_rc.w, g_rc.h);

    const char* argv[] = { "blender", "--factory-startup",
                           "--gpu-backend", "vulkan", nullptr };
    int ret = g_blender.Init(4, argv);
    LOGI("Blender_Init returned %{public}d", ret);
    if (ret != 0) {
        // Exit owns this reset only after a successful Init.
        g_blender.SetNativeWindow(nullptr, 0, 0);
        fail_startup("今朝3D初始化失败，请查看引擎日志。");
        return;
    }
    // Never announce a usable surface if initialization produced no live WM window.
    if (g_rc.running && !g_blender.IsRun()) {
        fail_startup("引擎未创建可用窗口，请检查 Vulkan 和启动资源。");
        g_blender.Exit();
        return;
    }
    {
        std::lock_guard<std::mutex> lock(g_surfaces_lock);
        auto main = g_surfaces.find(0);
        if (g_rc.running && main != g_surfaces.end()) {
            const auto &current = main->second;
            if (current.width != g_rc.w || current.height != g_rc.h)
                send_resize(0, current.width, current.height);
            g_rc.inited = true;
            apply_window_dpi(0, current.width != g_rc.w || current.height != g_rc.h);
            try_install_subwindow_hooks("RenderThreadMain");
        }
    }

    bool stepped = false;
    while (g_rc.running.load()) {
        if (!g_blender.IsRun()) {
            // Wait for in-flight input to finish before destroying the engine.
            std::lock_guard<std::mutex> lock(g_surfaces_lock);
            if (g_rc.running.exchange(false)) {
                g_startup_error.store("引擎窗口已关闭。");
            }
            g_rc.inited = false;
            break;
        }
        // Keep the splash until Step has returned and the WM window is still live.
        if (stepped && !g_rc.first_step_complete) g_rc.first_step_complete = true;
        if (!g_hooks_installed.load()) try_install_subwindow_hooks("Blender_Step");
        g_blender.Step();
        stepped = true;
    }

    g_rc.inited = false;
    if (g_blender2.SetDocumentHook) g_blender2.SetDocumentHook(nullptr);
    if (g_blender2.SetWindowCursorHook) g_blender2.SetWindowCursorHook(nullptr);
    if (g_blender.Exit) g_blender.Exit();
    LOGI("<<< RenderThread exit");
}

// ─────────────── XComponent 回调 ───────────────

// ─────────────── XComponent 输入回调 ───────────────

/* kind 编码与 libblender.so 中 Blender_OnPointerEvent 约定一致 */
enum : int {
    PTR_MOUSE_MOVE   = 0,
    PTR_MOUSE_DOWN   = 1,
    PTR_MOUSE_UP     = 2,
    PTR_TOUCH_DOWN   = 10,
    PTR_TOUCH_MOVE   = 11,
    PTR_TOUCH_UP     = 12,
    PTR_TOUCH_CANCEL = 13,
};

static napi_value ForwardKey(napi_env env, napi_callback_info info, bool with_id)
{
    size_t count = with_id ? 4 : 3;
    napi_value args[4]{};
    int32_t fields[4]{};
    if (napi_get_cb_info(env, info, &count, args, nullptr, nullptr) != napi_ok ||
        count != (with_id ? 4u : 3u)) return nullptr;
    for (size_t i = 0; i < count; ++i) {
        if (napi_get_value_int32(env, args[i], &fields[i + (with_id ? 0 : 1)]) != napi_ok)
            return nullptr;
    }
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    const auto [id, action, code, meta] = fields;
    if ((action != 0 && action != 1) || !resume_for_input(id)) return nullptr;
    if (with_id && g_blender2.OnKeyW) g_blender2.OnKeyW(id, action, code, meta);
    else if (id == 0 && g_blender.OnKeyEvent) g_blender.OnKeyEvent(action, code, meta);
    return nullptr;
}

static napi_value SendKeyEvent(napi_env env, napi_callback_info info)
{
    return ForwardKey(env, info, false);
}

static napi_value SendKeyEventW(napi_env env, napi_callback_info info)
{
    return ForwardKey(env, info, true);
}

// A density change need not change the physical extent. Re-use GHOST's
// normal resize queue so display queries stay on the engine thread.
static napi_value RefreshWindowDpi(napi_env env, napi_callback_info info)
{
    size_t count = 1;
    napi_value args[1]{};
    int32_t id = -1;
    if (napi_get_cb_info(env, info, &count, args, nullptr, nullptr) != napi_ok || count != 1 ||
        napi_get_value_int32(env, args[0], &id) != napi_ok) return nullptr;
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    if (accepts_input(id)) {
        const auto &surface = g_surfaces.at(id);
        if (surface.width && surface.height) send_resize(id, surface.width, surface.height);
    }
    return nullptr;
}

static napi_value ReleaseWindowInput(napi_env env, napi_callback_info info)
{
    size_t count = 1;
    napi_value args[1]{};
    int32_t id = -1;
    if (napi_get_cb_info(env, info, &count, args, nullptr, nullptr) != napi_ok || count != 1 ||
        napi_get_value_int32(env, args[0], &id) != napi_ok) return nullptr;
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    if (accepts_input(id)) reset_input(id);
    return nullptr;
}

// Caller holds g_surfaces_lock. A close callback can arrive after a failed load.
static bool retire_child_locked(int id) {
    if (id <= 0) return false;
    g_dpi_watches.erase(id);
    const bool waiting = g_waiting_children.erase(id) != 0;
    const bool active = g_surfaces.erase(id) != 0;
    g_pending_surfaces.erase(id);
    return waiting || active;
}

static void fail_child(int id) {
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    if (retire_child_locked(id) && input_ready(0) && g_blender2.OnSubClosed)
        g_blender2.OnSubClosed(id);
}

static napi_value ReportSubWindowFailure(napi_env env, napi_callback_info info)
{
    size_t count = 1;
    napi_value args[1]{};
    int32_t id = -1;
    if (napi_get_cb_info(env, info, &count, args, nullptr, nullptr) == napi_ok && count == 1 &&
        napi_get_value_int32(env, args[0], &id) == napi_ok && id > 0) fail_child(id);
    return nullptr;
}

static bool read_size(OH_NativeXComponent *comp, void *window, uint64_t &w, uint64_t &h,
                      bool allow_pending = true)
{
    if (!comp || !window) return false;
    // As with a 0x0 layout, keep the identity until a valid change or destroy.
    if (OH_NativeXComponent_GetXComponentSize(comp, window, &w, &h) != 0) {
        if (!allow_pending) return false;
        w = h = 0;
    }
    return w <= INT_MAX && h <= INT_MAX;
}

// Both lifecycle and surface locks are held; callbacks may initially report 0x0.
static void activate_surface(int id, const Surface &surface)
{
    if (id > 0) {
        if (!input_ready(0) || !g_blender2.OnSubSurfaceReady ||
            !g_waiting_children.erase(id)) return;
        g_surfaces.emplace(id, surface);
        g_blender2.OnSubSurfaceReady(id, surface.window, surface.width, surface.height);
        apply_window_dpi(id);
        return;
    }
    if (g_renderThread.joinable()) return;
    if (!g_blender.handle && !LoadBlenderCore()) {
        g_blender = {};
        g_blender2 = {};
        g_startup_error.store("今朝3D引擎加载失败，请检查安装包是否完整。");
        return;
    }
    g_surfaces.emplace(0, surface);
    g_rc.win = static_cast<OHNativeWindow *>(surface.window);
    g_rc.w = surface.width;
    g_rc.h = surface.height;
    g_rc.inited = false;
    g_rc.first_step_complete = false;
    g_rc.running = true;
    g_renderThread = std::thread(RenderThreadMain);
}

static void OnAnySurfaceCreated(OH_NativeXComponent *comp, void *window)
{
    const int id = component_id(comp);
    uint64_t w = 0, h = 0;
    if (id < 0 || !read_size(comp, window, w, h)) return;
    std::lock_guard<std::mutex> lifecycle(g_lifecycle);
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    if (g_surfaces.count(id) || active_id(comp, window) >= 0 ||
        (id > 0 && (!input_ready(0) || !g_waiting_children.count(id)))) return;
    if (id == 0) g_startup_error.store(nullptr);
    Surface surface{comp, window, uint32_t(w), uint32_t(h)};
    const auto watch = g_dpi_watches.find(id);
    if (watch != g_dpi_watches.end()) surface.dpi_ticket = watch->second.ticket;
    if (!w || !h) {
        g_pending_surfaces[id] = surface;
        return;
    }
    g_pending_surfaces.erase(id);
    activate_surface(id, surface);
}

static void OnAnySurfaceChanged(OH_NativeXComponent *comp, void *window)
{
    uint64_t w = 0, h = 0;
    if (!read_size(comp, window, w, h, false)) return;
    std::lock_guard<std::mutex> lifecycle(g_lifecycle);
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    const int id = active_id(comp, window);
    if (!w || !h) {
        if (id >= 0 && !g_surfaces.at(id).input_suspended) {
            g_surfaces.at(id).input_suspended = true;
            reset_input(id);
        }
        return;
    }
    if (id < 0) {
        const int candidate = component_id(comp);
        const auto it = g_pending_surfaces.find(candidate);
        if (it != g_pending_surfaces.end() && it->second.component == comp &&
            it->second.window == window) {
            g_pending_surfaces.erase(it);
            activate_surface(candidate, Surface{comp, window, uint32_t(w), uint32_t(h)});
        }
        return;
    }
    auto &surface = g_surfaces.at(id);
    if (!surface.input_suspended && surface.width == w && surface.height == h) return;
    surface.input_suspended = false;
    surface.width = uint32_t(w);
    surface.height = uint32_t(h);
    apply_window_dpi(id, true);
    if (input_ready(id)) send_resize(id, surface.width, surface.height);
}

static void OnAnySurfaceDestroyed(OH_NativeXComponent *comp, void *window)
{
    std::lock_guard<std::mutex> lifecycle(g_lifecycle);
    {
        std::lock_guard<std::mutex> lock(g_surfaces_lock);
        const int id = active_id(comp, window);
        if (id < 0) {
            for (auto it = g_pending_surfaces.begin(); it != g_pending_surfaces.end(); ++it) {
                if (it->second.component == comp && it->second.window == window) {
                    const int pending_id = it->first;
                    if (pending_id > 0) g_dpi_watches.erase(pending_id);
                    g_pending_surfaces.erase(it);
                    if (pending_id > 0 && g_waiting_children.erase(pending_id) &&
                        input_ready(0) && g_blender2.OnSubClosed)
                        g_blender2.OnSubClosed(pending_id);
                    break;
                }
            }
            return;
        }
        if (id > 0) {
            g_dpi_watches.erase(id);
            g_surfaces.erase(id);
            if (input_ready(0) && g_blender2.OnSubClosed) g_blender2.OnSubClosed(id);
            return;
        }
        // Wake GHOST before join. The UI thread cannot deliver more surfaces during join.
        if (input_ready(0) && g_blender2.OnSubClosed) {
            for (const int pending : g_waiting_children) g_blender2.OnSubClosed(pending);
        }
        g_waiting_children.clear();
        for (auto it = g_dpi_watches.begin(); it != g_dpi_watches.end();) {
            if (it->first != 0) it = g_dpi_watches.erase(it);
            else ++it;
        }
        {
            std::lock_guard<std::mutex> config(g_config_lock);
            g_rc.running = false;
        }
        g_runtime_changed.notify_all();
        g_surfaces.clear();
        g_pending_surfaces.clear();
    }
    if (g_renderThread.joinable()) g_renderThread.join();
    g_rc.win = nullptr;
    g_rc.w = g_rc.h = 0;
    g_rc.inited = false;
    g_rc.first_step_complete = false;
    g_hooks_installed = false;
}

// Keep native bookkeeping in sync with Blender_OnPointerEventW, including
// off-surface drags with valid negative coordinates.
static bool pointer_coordinates_valid(float x, float y)
{
    return double(x) >= double(INT32_MIN) && double(x) <= double(INT32_MAX) &&
           double(y) >= double(INT32_MIN) && double(y) <= double(INT32_MAX);
}

static void DispatchAnyTouch(OH_NativeXComponent *comp, void *window)
{
  std::lock_guard<std::mutex> lock(g_surfaces_lock);
  const int id = active_id(comp, window);
  if (!resume_for_input(id) || (!g_blender2.OnPointerW && !g_blender.OnPointerEvent)) return;
  OH_NativeXComponent_TouchEvent ev{};
  if (OH_NativeXComponent_GetTouchEvent(comp, window, &ev) != 0) return;
  if (ev.id >= 100) return;
  int kind = -1;
  switch (ev.type) {
    case OH_NATIVEXCOMPONENT_DOWN:   kind = 10; break;
    case OH_NATIVEXCOMPONENT_UP:     kind = 12; break;
    case OH_NATIVEXCOMPONENT_MOVE:   kind = 11; break;
    case OH_NATIVEXCOMPONENT_CANCEL: kind = 13; break;
    default: return;
  }
  if ((kind == PTR_TOUCH_UP || kind == PTR_TOUCH_CANCEL) && !pointer_coordinates_valid(ev.x, ev.y)) {
    // GHOST itself treats these as focus loss. Preserve the original callback.
    g_surfaces.at(id).mouse_down = 0;
    g_surfaces.at(id).scroll_remainder = 0.0;
  }
  if (g_blender2.OnPointerW) g_blender2.OnPointerW(id, kind, ev.id, ev.x, ev.y);
  else if (id == 0 && g_blender.OnPointerEvent) g_blender.OnPointerEvent(kind, ev.id, ev.x, ev.y);
}

#ifdef __OHOS__
// Positive OHOS deltas scroll backward. GHOST uses positive ticks for forward.
static int vertical_ticks(double delta, bool touchpad, double &remainder)
{
    if (!std::isfinite(delta) || delta == 0.0) return 0;
    if (!touchpad) {
        remainder = 0.0;
        return delta < 0 ? 1 : -1;
    }
    // Touchpad values are pixels. Limit the burst from one coalesced input.
    const double pixels = std::fmax(-320.0, std::fmin(320.0, remainder - delta));
    const int ticks = int(pixels / 40.0);
    remainder = pixels - 40.0 * ticks;
    return ticks;
}

// Called with g_surfaces_lock held. Pointer kinds 3/4 are wheel up/down.
static void dispatch_vertical(int id, Surface &surface, double delta, bool pad, float x, float y, int ctrl_tag, int32_t device)
{
    if (!resume_for_input(id) || !g_blender2.OnPointerW || !std::isfinite(x) || !std::isfinite(y) ||
        x < 0 || y < 0 || x >= surface.width || y >= surface.height) return;
    // Keep partial touchpad steps within the same Ctrl sample state.
    // Unknown samples form their own stream. Ignore invalid or empty deltas.
    if (!std::isfinite(delta) || delta == 0.0) return;
    if (pad && (surface.scroll_ctrl_tag != ctrl_tag || surface.scroll_device != device)) {
        surface.scroll_remainder = 0.0;
    }
    surface.scroll_ctrl_tag = ctrl_tag;
    surface.scroll_device = device;
    const int ticks = vertical_ticks(delta, pad, surface.scroll_remainder);
    for (int i = 0; i < std::abs(ticks); ++i) {
        g_blender2.OnPointerW(id, ticks > 0 ? 3 : 4, ctrl_tag, x, y);
    }
}

static void OnAnyAxis(OH_NativeXComponent *comp, ArkUI_UIInputEvent *event,
                      ArkUI_UIInputEvent_Type type)
{
    if (!event || type != ARKUI_UIINPUTEVENT_TYPE_AXIS) return;
    // Axis cancellation is independent of mouse cancellation and focus loss.
    // It can lack a tool or usable coordinates. Never forward its delta.
    const int action = OH_ArkUI_AxisEvent_GetAxisAction(event);
    const bool cancelled = action == UI_AXIS_EVENT_ACTION_CANCEL;
    const int tool = cancelled ? 0 : OH_ArkUI_UIInputEvent_GetToolType(event);
    const bool supported = tool == UI_INPUT_EVENT_TOOL_TYPE_MOUSE || tool == UI_INPUT_EVENT_TOOL_TYPE_TOUCHPAD;
    if (cancelled || (!supported && (action == UI_AXIS_EVENT_ACTION_BEGIN || action == UI_AXIS_EVENT_ACTION_END))) {
        std::lock_guard<std::mutex> lock(g_surfaces_lock);
        for (auto &entry : g_surfaces) {
            if (entry.second.component == comp) {
                entry.second.scroll_remainder = 0.0;
                break;
            }
        }
        return;
    }
    if (!supported) return;
    // Pointer kinds 3/4 only. Zero preserves the legacy unknown state.
    uint64_t modifiers = 0;
    const int ctrl_tag = OH_ArkUI_UIInputEvent_GetModifierKeyStates(event, &modifiers) == 0 ?
                             (modifiers & ARKUI_MODIFIER_KEY_CTRL ? 0x435401 : 0x435400) :
                             0;
    const int32_t device = OH_ArkUI_UIInputEvent_GetDeviceId(event);
    const double delta = OH_ArkUI_AxisEvent_GetVerticalAxisValue(event);
    const float x = OH_ArkUI_PointerEvent_GetX(event);
    const float y = OH_ArkUI_PointerEvent_GetY(event);
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    for (auto &entry : g_surfaces) {
        if (entry.second.component != comp) continue;
        // BEGIN can carry the first delta. END can finish a step even when no UPDATE follows.
        if (action == UI_AXIS_EVENT_ACTION_BEGIN) entry.second.scroll_remainder = 0.0;
        dispatch_vertical(entry.first, entry.second, delta,
                          tool == UI_INPUT_EVENT_TOOL_TYPE_TOUCHPAD, x, y, ctrl_tag, device);
        if (action == UI_AXIS_EVENT_ACTION_END) entry.second.scroll_remainder = 0.0;
        return;
    }
}
#endif

static void OnAnyMouse(OH_NativeXComponent *comp, void *window)
{
  std::lock_guard<std::mutex> lock(g_surfaces_lock);
  const int id = active_id(comp, window);
  if (!resume_for_input(id) || (!g_blender2.OnPointerW && !g_blender.OnPointerEvent)) return;
  OH_NativeXComponent_MouseEvent ev{};
  if (OH_NativeXComponent_GetMouseEvent(comp, window, &ev) != 0) return;
  // An interrupted drag may have no button and no matching release. Reset
  // only the live target window, using GHOST's idempotent focus-loss path.
  unsigned &down = g_surfaces.at(id).mouse_down;
  if (ev.action == OH_NATIVEXCOMPONENT_MOUSE_CANCEL) {
    reset_input(id);
    return;
  }
  int btn = 0;
  switch (ev.button) {
    case OH_NATIVEXCOMPONENT_LEFT_BUTTON:   btn = 0; break;
    case OH_NATIVEXCOMPONENT_MIDDLE_BUTTON: btn = 1; break;
    case OH_NATIVEXCOMPONENT_RIGHT_BUTTON:  btn = 2; break;
    case OH_NATIVEXCOMPONENT_NONE_BUTTON:
      // Recover the button only if this surface has one unambiguous press.
      if (ev.action == OH_NATIVEXCOMPONENT_MOUSE_RELEASE) {
        if (down == 1u) btn = 0;
        else if (down == 2u) btn = 1;
        else if (down == 4u) btn = 2;
        else if (down && !pointer_coordinates_valid(ev.x, ev.y)) {
          // No single button can be inferred. Match the GHOST invalid-up
          // focus reset, without guessing a release at a valid location.
          reset_input(id);
          if (!g_blender2.OnFocusLost && g_blender2.OnPointerW) {
            g_blender2.OnPointerW(id, PTR_MOUSE_UP, -1, ev.x, ev.y);
          }
          return;
        }
        else return;
      }
      else if (ev.action != OH_NATIVEXCOMPONENT_MOUSE_MOVE) return;
      break;
    default: if (ev.action != OH_NATIVEXCOMPONENT_MOUSE_MOVE) return; break;
  }
  int kind = -1;
  switch (ev.action) {
    case OH_NATIVEXCOMPONENT_MOUSE_MOVE:    kind = 0; break;
    case OH_NATIVEXCOMPONENT_MOUSE_PRESS:   kind = 1; break;
    case OH_NATIVEXCOMPONENT_MOUSE_RELEASE: kind = 2; break;
    default: return;
  }
  if (!pointer_coordinates_valid(ev.x, ev.y)) {
    if (kind != PTR_MOUSE_UP) return;
    // Forward the release for GHOST's own focus-loss path, even on hosts
    // where the separate OnFocusLost entry point is unavailable.
    down = 0;
    g_surfaces.at(id).scroll_remainder = 0.0;
  }
  auto &surface = g_surfaces.at(id);
  cursor_inside_locked(id, surface, ev.x >= 0 && ev.y >= 0 &&
                       ev.x < surface.width && ev.y < surface.height);
  if (kind == 1) down |= 1u << btn;
  if (kind == 2) down &= ~(1u << btn);
  if (g_blender2.OnPointerW) g_blender2.OnPointerW(id, kind, btn, ev.x, ev.y);
  else if (id == 0 && g_blender.OnPointerEvent) g_blender.OnPointerEvent(kind, btn, ev.x, ev.y);
}
static void OnAnyHover(OH_NativeXComponent *comp, bool inside)
{
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    for (auto &entry : g_surfaces) {
        if (entry.second.component == comp) {
            cursor_inside_locked(entry.first, entry.second, inside && accepts_input(entry.first));
            return;
        }
    }
}

static OH_NativeXComponent_Callback g_common_cbk = {
    OnAnySurfaceCreated, OnAnySurfaceChanged,
    OnAnySurfaceDestroyed, DispatchAnyTouch};
static OH_NativeXComponent_MouseEvent_Callback g_common_mouse_cbk = {
    OnAnyMouse, OnAnyHover};

struct SubWinReq {
  enum Kind { kCreate, kDestroy, kCursor = 2, kSave = 3 } kind;
  int id;
  int w, h;
  std::string title;
  uint64_t cursor_ticket = 0;
};

// A new ArkUI page may replace its callback while Blender is running.
static std::mutex g_callback_lock;
static napi_threadsafe_function g_tsfn = nullptr;
/* 由 ArkTS 侧提供的 JS 回调: (kind:number, id:number, w:number, h:number, title:string) */

static bool take_cursor_request(SubWinReq &req);

static void call_js_from_tsfn(napi_env env, napi_value js_cb, void *, void *data)
{
  auto *req = static_cast<SubWinReq *>(data);
  if (!req) return;
  if (req->kind == SubWinReq::kCursor && !take_cursor_request(*req)) {
    delete req;
    return;
  }
  if (req->kind == SubWinReq::kCreate) {
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    if (!g_waiting_children.count(req->id)) {
      delete req;
      return;
    }
  }
  napi_value receiver = nullptr, args[5]{};
  const bool sent = env && js_cb &&
      napi_get_undefined(env, &receiver) == napi_ok &&
      napi_create_int32(env, req->kind, &args[0]) == napi_ok &&
      napi_create_int32(env, req->id, &args[1]) == napi_ok &&
      napi_create_int32(env, req->w, &args[2]) == napi_ok &&
      napi_create_int32(env, req->h, &args[3]) == napi_ok &&
      napi_create_string_utf8(env, req->title.c_str(), NAPI_AUTO_LENGTH, &args[4]) == napi_ok &&
      napi_call_function(env, receiver, js_cb, 5, args, nullptr) == napi_ok;
  if (!sent && req->kind == SubWinReq::kCreate) fail_child(req->id);
  if (!sent && req->kind == SubWinReq::kCursor) {
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    auto it = g_surfaces.find(req->id);
    if (it != g_surfaces.end()) it->second.cursor_delivered = -1;
  }
  delete req;
}

static bool enqueue_request(SubWinReq *req)
{
    std::lock_guard<std::mutex> lock(g_callback_lock);
    if (g_tsfn) {
        const auto result = napi_call_threadsafe_function(g_tsfn, req, napi_tsfn_nonblocking);
        if (result == napi_ok) return true;
        if (result == napi_closing) g_tsfn = nullptr;
    }
    delete req;
    return false;
}

// One nonblocking notification per live surface. Recheck the ticket on
// delivery so an old page or reused ID cannot update a replacement window.
static uint64_t g_cursor_ticket = 0;

static int effective_cursor(const Surface &surface)
{
    return surface.cursor_inside && !surface.input_suspended ? surface.cursor_requested : 0;
}

// Caller holds g_surfaces_lock. The callback lock is always acquired second.
static void schedule_cursor_locked(int id, Surface &surface)
{
    if (surface.cursor_ticket || surface.cursor_delivered == effective_cursor(surface)) return;
    if (++g_cursor_ticket == 0) ++g_cursor_ticket;
    surface.cursor_ticket = g_cursor_ticket;
    if (!enqueue_request(new SubWinReq{SubWinReq::kCursor, id, 0, 0, "", surface.cursor_ticket})) {
        surface.cursor_ticket = 0;
    }
}

static void cursor_inside_locked(int id, Surface &surface, bool inside)
{
    surface.cursor_inside = inside;
    schedule_cursor_locked(id, surface);
}

static void host_window_cursor(int id, const void *window, int style)
{
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    if (!input_ready(id) || style < 0 || style > 2) return;
    auto &surface = g_surfaces.at(id);
    if (!window || window != surface.window) return;
    surface.cursor_requested = style;
    schedule_cursor_locked(id, surface);
}

static bool take_cursor_request(SubWinReq &req)
{
    std::lock_guard<std::mutex> lock(g_surfaces_lock);
    auto it = g_surfaces.find(req.id);
    if (it == g_surfaces.end() || !req.cursor_ticket ||
        it->second.cursor_ticket != req.cursor_ticket) return false;
    auto &surface = it->second;
    surface.cursor_ticket = 0;
    req.w = effective_cursor(surface);
    if (surface.cursor_delivered == req.w) return false;
    surface.cursor_delivered = req.w;
    return true;
}

static bool host_request_document(const char *name, const char *folder)
{
    if (!name || !folder) return false;
    std::string payload(name);
    payload.push_back('\n');
    payload.append(folder);
    return enqueue_request(new SubWinReq{SubWinReq::kSave, 0, 0, 0, payload});
}

static void host_request_create(int id, int w, int h, const char *title)
{
    {
        std::lock_guard<std::mutex> lock(g_surfaces_lock);
        if (id <= 0 || g_surfaces.count(id) || g_waiting_children.count(id)) return;
        if (!input_ready(0)) {
            // Invoked by GHOST itself, including a possible race with surface teardown.
            if (g_blender2.OnSubClosed) g_blender2.OnSubClosed(id);
            return;
        }
        g_waiting_children.insert(id);
    }
    if (!enqueue_request(new SubWinReq{SubWinReq::kCreate, id, w, h, title ? title : ""}))
        fail_child(id);
}

static void host_request_destroy(int id)
{
    if (id <= 0) return;
    {
        std::lock_guard<std::mutex> lock(g_surfaces_lock);
        retire_child_locked(id);
    }
    enqueue_request(new SubWinReq{SubWinReq::kDestroy, id, 0, 0, ""});
}

// Install on the render thread only. The UI thread never mutates GHOST hook pointers.
static void try_install_subwindow_hooks(const char * /*from*/)
{
    if (g_hooks_installed || !g_blender2.SetSubWindowHooks || !g_blender2.OnSubSurfaceReady ||
        !g_blender2.OnSubClosed || !g_rc.inited) return;
    {
        std::lock_guard<std::mutex> lock(g_callback_lock);
        if (!g_tsfn) return;
    }
    g_blender2.SetSubWindowHooks(host_request_create, host_request_destroy);
    if (g_blender2.SetDocumentHook) g_blender2.SetDocumentHook(host_request_document);
    if (g_blender2.SetWindowCursorHook) g_blender2.SetWindowCursorHook(host_window_cursor);
    g_hooks_installed = true;
}

static napi_value RegisterSubWindowCallback(napi_env env, napi_callback_info info)
{
    size_t argc = 1;
    napi_value argv[1]{}, name = nullptr;
    napi_threadsafe_function next = nullptr;
    if (napi_get_cb_info(env, info, &argc, argv, nullptr, nullptr) != napi_ok || argc != 1 ||
        napi_create_string_utf8(env, "SubWindowTSFn", NAPI_AUTO_LENGTH, &name) != napi_ok ||
        napi_create_threadsafe_function(env, argv[0], nullptr, name, 0, 1, nullptr, nullptr,
                                        nullptr, call_js_from_tsfn, &next) != napi_ok || !next) {
        napi_throw_error(env, nullptr, "Cannot create subwindow callback");
        return nullptr;
    }
    if (napi_unref_threadsafe_function(env, next) != napi_ok) {
        napi_release_threadsafe_function(next, napi_tsfn_abort);
        napi_throw_error(env, nullptr, "Cannot detach subwindow callback");
        return nullptr;
    }
    {
        std::lock_guard<std::mutex> lock(g_callback_lock);
        std::swap(next, g_tsfn);
    }
    if (next) {
        napi_release_threadsafe_function(next, napi_tsfn_abort);
        // The previous TSFN may have dropped queued notifications on abort.
        std::lock_guard<std::mutex> lock(g_surfaces_lock);
        for (auto &entry : g_surfaces) {
            auto &surface = entry.second;
            surface.cursor_ticket = 0;
            surface.cursor_delivered = -1;
            schedule_cursor_locked(entry.first, surface);
        }
    }
    return nullptr;
}

EXTERN_C_START
static napi_value NapiInit(napi_env env, napi_value exports)
{
  napi_property_descriptor desc[] = {
    { "prepareRuntime",         nullptr, PrepareRuntime,          nullptr, nullptr, nullptr, napi_default, nullptr },
    { "getStartupError",        nullptr, StartupError,            nullptr, nullptr, nullptr, napi_default, nullptr },
    { "sendKeyEvent",           nullptr, SendKeyEvent,            nullptr, nullptr, nullptr, napi_default, nullptr },
    { "isBlenderReady",         nullptr, IsBlenderReady,          nullptr, nullptr, nullptr, napi_default, nullptr },
    { "registerSubWindowCallback", nullptr, RegisterSubWindowCallback, nullptr, nullptr, nullptr, napi_default, nullptr },
    { "reportSubWindowFailure", nullptr, ReportSubWindowFailure, nullptr, nullptr, nullptr, napi_default, nullptr },
    { "beginWindowDpi",         nullptr, BeginWindowDpi,          nullptr, nullptr, nullptr, napi_default, nullptr },
    { "setWindowDpi",           nullptr, SetWindowDpi,            nullptr, nullptr, nullptr, napi_default, nullptr },
    { "refreshWindowDpi",       nullptr, RefreshWindowDpi,        nullptr, nullptr, nullptr, napi_default, nullptr },
    { "releaseWindowInput",     nullptr, ReleaseWindowInput,      nullptr, nullptr, nullptr, napi_default, nullptr },
    { "sendKeyEventW",          nullptr, SendKeyEventW,           nullptr, nullptr, nullptr, napi_default, nullptr },
  };
  napi_define_properties(env, exports, sizeof(desc) / sizeof(desc[0]), desc);

  napi_value xcompObj;
  if (napi_get_named_property(env, exports, OH_NATIVE_XCOMPONENT_OBJ, &xcompObj) == napi_ok) {
    OH_NativeXComponent *nx = nullptr;
    if (napi_unwrap(env, xcompObj, (void **)&nx) == napi_ok && nx) {
      // Read the ID again on creation: the component may outlive its first surface.
      OH_NativeXComponent_RegisterCallback(nx, &g_common_cbk);
      OH_NativeXComponent_RegisterMouseEventCallback(nx, &g_common_mouse_cbk);
#ifdef __OHOS__
      if (OH_NativeXComponent_RegisterFocusEventCallback(nx, OnAnyFocus) != 0) {
          LOGE("Cannot register XComponent focus callback; using incoming input to check size");
      }
      if (OH_NativeXComponent_RegisterUIInputEventCallback(nx, OnAnyAxis,
                                                          ARKUI_UIINPUTEVENT_TYPE_AXIS) != 0) {
          LOGE("Cannot register XComponent axis callback");
      }
#endif
    }
  }
  return exports;
}
EXTERN_C_END

static napi_module demoModule = {
    .nm_version = 1, .nm_flags = 0, .nm_filename = nullptr,
    .nm_register_func = NapiInit, .nm_modname = "entry",
    .nm_priv = nullptr, .reserved = {0},
};
extern "C" __attribute__((constructor)) void RegisterEntryModule(void) {
    napi_module_register(&demoModule);
}
