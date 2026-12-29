/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup creator
 */

#include <cstdlib>
#include <cstring>

#ifdef WIN32
#  include "utfconv.hh"
#  include <windows.h>
#  ifdef WITH_CPU_CHECK
#    pragma comment(linker, "/include:cpu_check_win32")
#  endif
#endif

#if defined(WITH_TBB_MALLOC) && defined(_MSC_VER) && defined(NDEBUG)
#  pragma comment(lib, "tbbmalloc_proxy.lib")
#  pragma comment(linker, "/include:__TBB_malloc_proxy")
#endif

#include "MEM_guardedalloc.h"

#include "CLG_log.h"

#include "DNA_genfile.h"

#include "BLI_fftw.hh"
#include "BLI_string.h"
#include "BLI_system.h"
#include "BLI_task.h"
#include "BLI_threads.h"
#include "BLI_utildefines.h"

/* Mostly initialization functions. */
#include "BKE_appdir.hh"
#include "BKE_blender.hh"
#include "BKE_brush.hh"
#include "BKE_callbacks.hh"
#include "BKE_context.hh"
#include "BKE_cpp_types.hh"
#include "BKE_global.hh"
#include "BKE_idtype.hh"
#include "BKE_material.hh"
#include "BKE_modifier.hh"
#include "BKE_node.hh"
#include "BKE_particle.h"
#include "BKE_shader_fx.h"
#include "BKE_sound.h"
#include "BKE_vfont.hh"
#include "BKE_volume.hh"

#ifndef WITH_PYTHON_MODULE
#  include "BLI_args.h"
#endif

#include "DEG_depsgraph.hh"

#include "IMB_imbuf.hh" /* For #IMB_init. */

#include "MOV_util.hh"

#include "RE_engine.h"
#include "RE_texture.h"

#include "ED_datafiles.h"

#include "WM_api.hh"

#include "RNA_define.hh"

#ifdef WITH_OPENGL_BACKEND
#  include "GPU_compilation_subprocess.hh"
#endif

#ifdef WITH_FREESTYLE
#  include "FRS_freestyle.h"
#endif

#include <csignal>

#ifdef __FreeBSD__
#  include <floatingpoint.h>
#endif

#ifdef WITH_BINRELOC
#  include "binreloc.h"
#endif

#ifdef WITH_LIBMV
#  include "libmv-capi.h"
#elif defined(WITH_CYCLES_LOGGING)
#  include "CCL_api.h"
#endif

#include "creator_intern.h" /* Own include. */

/* OHOS PATCH 
 *  引入 hilog 作为输出，其他环境下则什么也不做。*/
#ifdef __OHOS__
  #include <hilog/log.h>
  #undef LOG_TAG
  #define LOG_TAG "BlenderGPU"
  #define LOGI(f, ...) OH_LOG_INFO(LOG_APP, f, ##__VA_ARGS__)
  #define LOGE(f, ...) OH_LOG_ERROR(LOG_APP, f, ##__VA_ARGS__)
#else
  #define LOGI(f, ...) ((void)0)
  #define LOGE(f, ...) ((void)0)
#endif

/* -------------------------------------------------------------------- */
/** \name Local Defines
 * \{ */

/* When building as a Python module, don't use special argument handling
 * so the module loading logic can control the `argv` & `argc`. */
#if defined(WIN32) && !defined(WITH_PYTHON_MODULE)
#  define USE_WIN32_UNICODE_ARGS
#endif

/** \} */

/* -------------------------------------------------------------------- */
/** \name Local Application State
 * \{ */

/* Written to by `creator_args.cc`. */
ApplicationState app_state = []() {
  ApplicationState app_state{};
  app_state.signal.use_crash_handler = true;
  app_state.signal.use_abort_handler = true;
  app_state.exit_code_on_error.python = 0;
  app_state.main_arg_deferred = nullptr;
  return app_state;
}();

/** \} */

/* -------------------------------------------------------------------- */
/** \name Application Level Callbacks
 *
 * Initialize callbacks for the modules that need them.
 * \{ */

static void callback_mem_error(const char *errorStr)
{
  fputs(errorStr, stderr);
  fflush(stderr);
}

static void main_callback_setup()
{
  /* Error output from the guarded allocation routines. */
  MEM_set_error_callback(callback_mem_error);
}

/** Free data on early exit (if Python calls `sys.exit()` while parsing args for eg). */
struct CreatorAtExitData {
#ifndef WITH_PYTHON_MODULE
  bArgs *ba;
#endif

#ifdef USE_WIN32_UNICODE_ARGS
  char **argv;
  int argv_num;
#endif

#if defined(WITH_PYTHON_MODULE) && !defined(USE_WIN32_UNICODE_ARGS)
  void *_empty; /* Prevent empty struct error with MSVC. */
#endif
};

static void callback_main_atexit(void *user_data)
{
  CreatorAtExitData *app_init_data = static_cast<CreatorAtExitData *>(user_data);

#ifndef WITH_PYTHON_MODULE
  if (app_init_data->ba) {
    BLI_args_destroy(app_init_data->ba);
    app_init_data->ba = nullptr;
  }
#else
  UNUSED_VARS(app_init_data); /* May be unused. */
#endif

#ifdef USE_WIN32_UNICODE_ARGS
  if (app_init_data->argv) {
    while (app_init_data->argv_num) {
      free((void *)app_init_data->argv[--app_init_data->argv_num]);
    }
    free((void *)app_init_data->argv);
    app_init_data->argv = nullptr;
  }
#else
  UNUSED_VARS(app_init_data); /* May be unused. */
#endif
}

static void callback_clg_fatal(void *fp)
{
  BLI_system_backtrace(static_cast<FILE *>(fp));
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Blender as a Stand-Alone Python Module (bpy)
 *
 * While not officially supported, this can be useful for Python developers.
 * See: https://developer.blender.org/docs/handbook/building_blender/python_module/
 * \{ */

#ifdef WITH_PYTHON_MODULE

/* Called in `bpy_interface.cc` when building as a Python module. */
int main_python_enter(int argc, const char **argv);
void main_python_exit();

/* Rename the `main(..)` function, allowing Python initialization to call it. */
#  define main main_python_enter
static void *evil_C = nullptr;

#  ifdef __APPLE__
/* Environment is not available in macOS shared libraries. */
#    include <crt_externs.h>
char **environ = nullptr;
#  endif /* __APPLE__ */

#endif /* WITH_PYTHON_MODULE */

/** \} */

/* -------------------------------------------------------------------- */
/** \name GMP Allocator Workaround
 * \{ */

#if (defined(WITH_TBB_MALLOC) && defined(_MSC_VER) && defined(NDEBUG) && defined(WITH_GMP)) || \
    defined(DOXYGEN)
#  include "gmp.h"
#  include "tbb/scalable_allocator.h"

void *gmp_alloc(size_t size)
{
  return scalable_malloc(size);
}
void *gmp_realloc(void *ptr, size_t /*old_size*/, size_t new_size)
{
  return scalable_realloc(ptr, new_size);
}

void gmp_free(void *ptr, size_t /*size*/)
{
  scalable_free(ptr);
}
/**
 * Use TBB's scalable_allocator on Windows.
 * `TBBmalloc` correctly captures all allocations already,
 * however, GMP is built with MINGW since it doesn't build with MSVC,
 * which TBB has issues hooking into automatically.
 */
void gmp_blender_init_allocator()
{
  mp_set_memory_functions(gmp_alloc, gmp_realloc, gmp_free);
}
#endif

/** \} */

/* -------------------------------------------------------------------- */
/** \name Main Function
 * \{ */

#if defined(__APPLE__)
extern "C" int GHOST_HACK_getFirstFile(char buf[]);
#endif

/**
 * Blender's main function responsibilities are:
 * - setup subsystems.
 * - handle arguments.
 * - run #WM_main() event loop,
 *   or exit immediately when running in background-mode.
 */
int main(int argc,
#ifdef USE_WIN32_UNICODE_ARGS
         const char ** /*argv_c*/
#else
         const char **argv
#endif
)
{
  bContext *C;
#ifndef WITH_PYTHON_MODULE
  bArgs *ba;
#endif

  /* Ensure we free data on early-exit. */
  CreatorAtExitData app_init_data = {nullptr};
  BKE_blender_atexit_register(callback_main_atexit, &app_init_data);

/* Un-buffered `stdout` makes `stdout` and `stderr` better synchronized, and helps
 * when stepping through code in a debugger (prints are immediately
 * visible). However disabling buffering causes lock contention on windows
 * see #76767 for details, since this is a debugging aid, we do not enable
 * the un-buffered behavior for release builds. */
#ifndef NDEBUG
  setvbuf(stdout, nullptr, _IONBF, 0);
#endif

#ifdef WIN32
#  ifdef USE_WIN32_UNICODE_ARGS
  /* Win32 Unicode Arguments. */
  {
    /* NOTE: Can't use `guardedalloc` allocation here, as it's not yet initialized
     * (it depends on the arguments passed in, which is what we're getting here!). */
    wchar_t **argv_16 = CommandLineToArgvW(GetCommandLineW(), &argc);
    app_init_data.argv = static_cast<char **>(malloc(argc * sizeof(char *)));
    for (int i = 0; i < argc; i++) {
      app_init_data.argv[i] = alloc_utf_8_from_16(argv_16[i], 0);
    }
    LocalFree(argv_16);

    /* Free on early-exit. */
    app_init_data.argv_num = argc;
  }
  const char **argv = const_cast<const char **>(app_init_data.argv);
#  endif /* USE_WIN32_UNICODE_ARGS */
#endif   /* WIN32 */

#if defined(WITH_OPENGL_BACKEND) && BLI_SUBPROCESS_SUPPORT
  if (STREQ(argv[0], "--compilation-subprocess")) {
    BLI_assert(argc == 2);
    GPU_compilation_subprocess_run(argv[1]);
    return 0;
  }
#endif

  /* NOTE: Special exception for guarded allocator type switch:
   *       we need to perform switch from lock-free to fully
   *       guarded allocator before any allocation happened.
   */
  {
    int i;
    for (i = 0; i < argc; i++) {
      if (STR_ELEM(argv[i], "-d", "--debug", "--debug-memory", "--debug-all")) {
        printf("Switching to fully guarded memory allocator.\n");
        MEM_use_guarded_allocator();
        break;
      }
      if (STR_ELEM(argv[i], "--", "-c", "--command")) {
        break;
      }
    }
    MEM_init_memleak_detection();
  }

#ifdef BUILD_DATE
  {
    const time_t temp_time = build_commit_timestamp;
    const tm *tm = gmtime(&temp_time);
    if (LIKELY(tm)) {
      strftime(build_commit_date, sizeof(build_commit_date), "%Y-%m-%d", tm);
      strftime(build_commit_time, sizeof(build_commit_time), "%H:%M", tm);
    }
    else {
      const char *unknown = "date-unknown";
      STRNCPY(build_commit_date, unknown);
      STRNCPY(build_commit_time, unknown);
    }
  }
#endif

  /* Initialize logging. */
  CLG_init();
  CLG_fatal_fn_set(callback_clg_fatal);

  C = CTX_create();

#ifdef WITH_PYTHON_MODULE
#  ifdef __APPLE__
  environ = *_NSGetEnviron();
#  endif

#  undef main
  evil_C = C;
#endif

#ifdef WITH_BINRELOC
  br_init(nullptr);
#endif

#ifdef WITH_LIBMV
  libmv_initLogging(argv[0]);
#elif defined(WITH_CYCLES_LOGGING)
  CCL_init_logging(argv[0]);
#endif

#if defined(WITH_TBB_MALLOC) && defined(_MSC_VER) && defined(NDEBUG) && defined(WITH_GMP)
  gmp_blender_init_allocator();
#endif

  main_callback_setup();

#if defined(__APPLE__) && !defined(WITH_PYTHON_MODULE) && !defined(WITH_HEADLESS)
  /* Patch to ignore argument finder gives us (PID?). */
  if (argc == 2 && STRPREFIX(argv[1], "-psn_")) {
    static char firstfilebuf[512];

    argc = 1;

    if (GHOST_HACK_getFirstFile(firstfilebuf)) {
      argc = 2;
      argv[1] = firstfilebuf;
    }
  }
#endif

#ifdef __FreeBSD__
  fpsetmask(0);
#endif

  /* Initialize path to executable. */
  BKE_appdir_program_path_init(argv[0]);

  BLI_threadapi_init();

  DNA_sdna_current_init();

  BKE_blender_globals_init(); /* `blender.cc` */

  BKE_cpp_types_init();
  BKE_idtype_init();
  BKE_modifier_init();
  BKE_shaderfx_init();
  BKE_volumes_init();
  DEG_register_node_types();

  BKE_brush_system_init();
  RE_texture_rng_init();

  BKE_callback_global_init();

/* First test for background-mode (#Global.background). */
#ifndef WITH_PYTHON_MODULE
  ba = BLI_args_create(argc, argv); /* Skip binary path. */

  /* Ensure we free on early exit. */
  app_init_data.ba = ba;

  main_args_setup(C, ba, false);

  /* Begin argument parsing, ignore leaks so arguments that call #exit
   * (such as `--version` & `--help`) don't report leaks. */
  MEM_use_memleak_detection(false);

  /* Parse environment handling arguments. */
  BLI_args_parse(ba, ARG_PASS_ENVIRONMENT, nullptr, nullptr);

#else
  /* Using preferences or user startup makes no sense for #WITH_PYTHON_MODULE. */
  G.factory_startup = true;
#endif

  /* After parsing #ARG_PASS_ENVIRONMENT such as `--env-*`,
   * since they impact `BKE_appdir` behavior. */
  BKE_appdir_init();

  /* After parsing number of threads argument. */
  BLI_task_scheduler_init();

  /* Initialize FFTW threading support. */
  blender::fftw::initialize_float();

#ifndef WITH_PYTHON_MODULE
  /* The settings pass includes:
   * - Background-mode assignment (#Global.background), checked by other subsystems
   *   which may be skipped in background mode.
   * - The animation player may be launched which takes over argument passing,
   *   initializes the sub-systems it needs which have not yet been started.
   *   The animation player will call `exit(..)` too, so code after this call
   *   never runs when it's invoked.
   * - All the `--debug-*` flags.
   */
  BLI_args_parse(ba, ARG_PASS_SETTINGS, nullptr, nullptr);

  main_signal_setup();
#endif

  /* Must be initialized after #BKE_appdir_init to account for color-management paths. */
  IMB_init();
  /* Keep after #ARG_PASS_SETTINGS since debug flags are checked. */
  MOV_init();

  /* After #ARG_PASS_SETTINGS arguments, this is so #WM_main_playanim skips #RNA_init. */
  RNA_init();

  RE_engines_init();
  blender::bke::node_system_init();
  BKE_particle_init_rng();
  /* End second initialization. */

#if defined(WITH_PYTHON_MODULE) || defined(WITH_HEADLESS)
  /* Python module mode ALWAYS runs in background-mode (for now). */
  G.background = true;
  /* Manually using `--background` also forces the audio device. */
  BKE_sound_force_device("None");
#else
  if (G.background) {
    main_signal_setup_background();
  }
#endif

  /* Background render uses this font too. */
  BKE_vfont_builtin_register(datatoc_bfont_pfb, datatoc_bfont_pfb_size);

  /* Initialize FFMPEG if built in, also needed for background-mode if videos are
   * rendered via FFMPEG. */
  BKE_sound_init_once();

  BKE_materials_init();

#ifndef WITH_PYTHON_MODULE
  if (G.background == 0) {
    BLI_args_parse(ba, ARG_PASS_SETTINGS_GUI, nullptr, nullptr);
  }
  BLI_args_parse(ba, ARG_PASS_SETTINGS_FORCE, nullptr, nullptr);
#endif

  WM_init(C, argc, argv);

#ifndef WITH_PYTHON
  printf(
      "\n* WARNING * - Blender compiled without Python!\n"
      "this is not intended for typical usage\n\n");
#endif

#ifdef WITH_FREESTYLE
  /* Initialize Freestyle. */
  FRS_init();
  FRS_set_context(C);
#endif

/* OK we are ready for it. */
#ifndef WITH_PYTHON_MODULE
  /* Handles #ARG_PASS_FINAL. */
  BLI_args_parse(ba, ARG_PASS_FINAL, main_args_handle_load_file, C);
#endif

  /* Explicitly free data allocated for argument parsing:
   * - `ba`
   * - `argv` on WIN32.
   */
  callback_main_atexit(&app_init_data);
  BKE_blender_atexit_unregister(callback_main_atexit, &app_init_data);

  /* End argument parsing, allow memory leaks to be printed. */
  MEM_use_memleak_detection(true);

/* Paranoid, avoid accidental re-use. */
#ifndef WITH_PYTHON_MODULE
  ba = nullptr;
  (void)ba;
#endif

#ifdef USE_WIN32_UNICODE_ARGS
  argv = nullptr;
  (void)argv;
#endif

#ifndef WITH_PYTHON_MODULE
  if (G.background) {
    int exit_code;
    if (app_state.main_arg_deferred != nullptr) {
      exit_code = main_arg_deferred_handle();
      main_arg_deferred_free();
    }
    else {
      exit_code = G.is_break ? EXIT_FAILURE : EXIT_SUCCESS;
    }
    /* Using window-manager API in background-mode is a bit odd, but works fine. */
    WM_exit(C, exit_code);
  }
  else {
    /* Not supported, although it could be made to work if needed. */
    BLI_assert(app_state.main_arg_deferred == nullptr);

    /* Shows the splash as needed. */
    WM_init_splash_on_startup(C);

    WM_main(C);
  }
  /* Neither #WM_exit, #WM_main return, this quiets CLANG's `unreachable-code-return` warning. */
  BLI_assert_unreachable();

#endif /* !WITH_PYTHON_MODULE */

  return 0;

} /* End of `int main(...)` function. */

#ifdef WITH_PYTHON_MODULE
void main_python_exit()
{
  WM_exit_ex((bContext *)evil_C, true, false);
  evil_C = nullptr;
}
#endif

/** \} */

/* OHOS Patch */
#ifdef __OHOS__
#include <stdio.h>
#include "BKE_context.hh"
#include "DNA_windowmanager_types.h"
#include "DNA_screen_types.h"
#include "BLI_listbase.h"
#include "GPU_platform.hh"
#include "../../intern/ghost/blender_ohos_api.h"

/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Internal diagnostics only. All timings are host wall time. The draw phase
 * includes swaps. A swap is not evidence of scan-out or of an object edit. */
#include <algorithm>
#include <chrono>
#include <cstdint>
namespace {
uint32_t jz54_add(uint32_t a, uint32_t b)
{
  return UINT32_MAX - a < b ? UINT32_MAX : a + b;
}

struct JZ54Batch {
  static constexpr unsigned count = 64;
  unsigned n = 0, moves = 0, merged = 0, slow = 0, no_present = 0, presents = 0;
  uint32_t totals[count] = {}, queue_age[count] = {};
  uint64_t stages[4] = {}, swap_us = 0;
};
thread_local JZ54Batch jz54_batch;
struct JZ54Step;
thread_local JZ54Step *jz54_active = nullptr;

struct JZ54Step {
  JZ54Step *previous = jz54_active;
  bool valid;
  unsigned phase = 0;
  uint32_t moved = 0, replaced = 0, max_age = 0, swaps = 0, swap_us = 0;
  uint64_t time[5];

  static uint64_t now()
  {
    using namespace std::chrono;
    return duration_cast<microseconds>(steady_clock::now().time_since_epoch()).count();
  }
  static uint32_t diff(uint64_t a, uint64_t b)
  {
    return b <= a ? 0u : uint32_t(std::min<uint64_t>(UINT32_MAX, b - a));
  }
  explicit JZ54Step(bool first_draw) : valid(!first_draw && !previous)
  {
    if (previous) {
      previous->valid = false;
    }
    if (first_draw) {
      jz54_batch = {};
    }
    jz54_active = this;
    if (valid) {
      time[0] = now();
    }
  }
  ~JZ54Step() { jz54_active = previous; }
  void mark()
  {
    if (!valid || !moved || phase >= 4) {
      valid = false;
      return;
    }
    time[++phase] = now();
    if (phase != 4) {
      return;
    }
    valid = false;
    JZ54Batch &b = jz54_batch;
    for (int i = 0; i < 4; ++i) {
      b.stages[i] += diff(time[i], time[i + 1]);
    }
    const uint32_t total = diff(time[0], time[4]);
    b.slow += total > 16667;
    b.moves = jz54_add(b.moves, moved);
    b.merged = jz54_add(b.merged, replaced);
    b.presents = jz54_add(b.presents, swaps);
    b.no_present += swaps == 0;
    b.swap_us += swap_us;
    b.queue_age[b.n] = max_age;
    b.totals[b.n++] = total;
    if (b.n == b.count) {
      std::sort(b.totals, b.totals + b.count);
      std::sort(b.queue_age, b.queue_age + b.count);
      LOGI("JZSTEP54 motion=64 us p50=%{public}u p95=%{public}u max=%{public}u "
           "events=%{public}u handlers=%{public}u notify=%{public}u draw=%{public}u "
           "swapInStep=%{public}u over16667=%{public}u presents=%{public}u none=%{public}u "
           "moves=%{public}u merged=%{public}u oldestMs95=%{public}u oldestMsMax=%{public}u",
           b.totals[31], b.totals[60], b.totals[63], unsigned(b.stages[0] / b.count),
           unsigned(b.stages[1] / b.count), unsigned(b.stages[2] / b.count),
           unsigned(b.stages[3] / b.count), unsigned(b.swap_us / b.count),
           b.slow, b.presents, b.no_present, b.moves, b.merged, b.queue_age[60], b.queue_age[63]);
      b = {};
    }
  }
};
}  // namespace

extern "C" __attribute__((visibility("hidden")))
void jinzhao_ohos_motion_drain(uint32_t moves, uint32_t merged, uint32_t oldest_ms, bool partial)
{
  JZ54Step *s = jz54_active;
  if (!s || !s->valid) {
    return;
  }
  if (partial || s->phase) {
    s->valid = false;
    return;
  }
  s->moved = jz54_add(s->moved, moves);
  s->replaced = jz54_add(s->replaced, merged);
  s->max_age = std::max(s->max_age, oldest_ms);
}

extern "C" __attribute__((visibility("hidden"))) void jinzhao_ohos_motion_swap(uint32_t us)
{
  JZ54Step *s = jz54_active;
  if (s && s->valid) {
    s->swaps = jz54_add(s->swaps, 1);
    s->swap_us = jz54_add(s->swap_us, us);
  }
}


/* Blender_Step 循环中所需函数（之后考虑改为包含头文件） */
void wm_event_do_refresh_wm_and_depsgraph(bContext *C);
void wm_window_events_process(const bContext *C);
void wm_event_do_handlers(bContext *C);
void wm_event_do_notifiers(bContext *C);
void wm_draw_update(bContext *C);

/* 保存原 main 里的核心上下文指针 */
static bContext *g_C = nullptr;
static bool g_first_frame_pending = false;

/* Surface and pixel size owned by the ArkUI XComponent. */
extern "C" {
void *g_ghost_ohos_native_window = nullptr;
uint32_t g_ghost_ohos_win_w = 0;
uint32_t g_ghost_ohos_win_h = 0;
}

/**
 * SetNativeWindow
 * ArkTS 侧向 Blender 侧传入 NativeWindow 用于之后渲染
 */
extern "C" __attribute__((visibility("default"))) void Blender_SetNativeWindow(void* native_window,
                                        uint32_t w, uint32_t h) {
    g_ghost_ohos_native_window = native_window;
    g_ghost_ohos_win_w = w;
    g_ghost_ohos_win_h = h;
}

/* 强制使用 Vulkan 后端（避免 Blender 默认挑 OpenGL）（虽然好像并没有什么用） */
static void force_vulkan_backend() {
    // extern UserDef U;
    U.gpu_backend = GPU_BACKEND_VULKAN;
}

/**
 * Blender_Init
 */
extern "C" __attribute__((visibility("default"))) int Blender_Init(int real_argc, const char** real_argv) {
    // 消除未使用的参数警告
    if (g_C || !g_ghost_ohos_native_window || !g_ghost_ohos_win_w || !g_ghost_ohos_win_h) {
        return -1;
    }
    (void)real_argc;
    (void)real_argv;

    LOGI("====> [Blender SO] Blender_Init: starting engine...\n");
    
    /* ---- 构造一个假的 argv，满足 Blender 内部的各种初始化需求 ---- */
    /* （后续考虑在鸿蒙侧直接传入真实的参数） */
    const char* fake_argv[] = {
        "blender",                  /* argv[0] = 程序名 */
        "--factory-startup",        /* 跳过读取用户配置 */
        "--gpu-backend", "vulkan",  /* 强制启用 vulkan 后端 */
        NULL
    };
    int argc = 4;
    const char** argv = fake_argv;

    LOGI("  [1/10] MEM init...\n");
    MEM_init_memleak_detection();
    LOGI("  [2/10] CLG init...\n");
    CLG_init();
    CLG_fatal_fn_set(callback_clg_fatal);
    main_callback_setup();
    LOGI("  [3/10] Pre-CTX globals...\n");
    BKE_appdir_program_path_init(argv[0]);
    BLI_threadapi_init();
    LOGI("  [4/10] CTX_create...\n");
    g_C = CTX_create();
    LOGI("  [5/10] DNA + types...\n");
    DNA_sdna_current_init();
    BKE_blender_globals_init();
    BKE_cpp_types_init();
    BKE_idtype_init();
    BKE_modifier_init();
    BKE_shaderfx_init();
    BKE_volumes_init();
    DEG_register_node_types();
    BKE_brush_system_init();
    RE_texture_rng_init();
    BKE_callback_global_init();
    LOGI("  [6/10] Factory + appdir...\n");
    G.factory_startup = true;
    G.background = false;
    BKE_appdir_init();
    BLI_task_scheduler_init();
    blender::fftw::initialize_float();
    IMB_init();
    MOV_init();
    LOGI("  [7/10] RNA + RE + NodeSystem + Particle...\n");
    RNA_init();
    RE_engines_init();
    blender::bke::node_system_init();
    BKE_particle_init_rng();
    LOGI("  [8/10] Font + Sound + Materials...\n");
    BKE_vfont_builtin_register(datatoc_bfont_pfb, datatoc_bfont_pfb_size);
    BKE_sound_init_once();
    BKE_materials_init();
    LOGI("  [9/10] Force vulkan backend...\n");
    force_vulkan_backend();
    // bpy_interface.cc sets isolated PyConfig.home from BLENDER_SYSTEM_PYTHON.
    LOGI("  [10/10] WM_init (will create GHOST Vulkan context)...\n");
    WM_init(g_C, argc, argv);
    g_first_frame_pending = true;
    LOGI("====> [Blender SO] Blender_Init: OK (Vulkan: %{public}d)\n", GPU_BACKEND_VULKAN);
    return 0;
}

/**
 * Blender_Step
 */
extern "C" __attribute__((visibility("default"))) void Blender_Step(void) {
    if (!g_C) {
      LOGI("[FATAL] Main context is nullptr!\n");
      return;
    };
    
    wmWindowManager* wm = CTX_wm_manager(g_C);
    
    if (!wm || wm->windows.first == nullptr) {
      LOGI("[FATAL] Window Manager is nullptr!\n");
      return;
    };

    // WM_main refreshes the scene before the first operator runs. Match it once
    // per context, after the bridge has installed its subwindow hooks.
    const bool first_draw = g_first_frame_pending;
    if (first_draw) {
        LOGI("Astra038 first depsgraph refresh");
        wm_event_do_refresh_wm_and_depsgraph(g_C);
        if (!Blender_IsRunning()) {
            return;
        }
        g_first_frame_pending = false;
    }
    JZ54Step step54(first_draw);
    wm_window_events_process(g_C);
    step54.mark();
    wm_event_do_handlers(g_C);
    step54.mark();
    wm_event_do_notifiers(g_C);
    step54.mark();
    if (first_draw) {
        LOGI("Astra038 first draw begin");
        wmWindowManager *manager = CTX_wm_manager(g_C);
        auto *win = manager ? static_cast<wmWindow *>(manager->windows.first) : nullptr;
        bScreen *screen = win ? WM_window_get_active_screen(win) : nullptr;
        if (screen) {
            LISTBASE_FOREACH (ScrArea *, area, &screen->areabase) {
                const rcti &r = area->totrct;
                LOGI("Astra038 area type=%{public}d rect=%{public}d,%{public}d,%{public}d,%{public}d",
                     int(area->spacetype), r.xmin, r.ymin, r.xmax, r.ymax);
            }
        }
    }
    wm_draw_update(g_C);
    step54.mark();
    if (first_draw) {
        LOGI("Astra038 first draw end");
    }
}

/**
 * Blender_IsRunning
 */
extern "C" __attribute__((visibility("default"))) int Blender_IsRunning(void) {
    if (!g_C) return 0;
    
    wmWindowManager* wm = CTX_wm_manager(g_C);
    if (!wm) return 0;
    
    return (wm->windows.first == nullptr) ? 0 : 1;
}

/**
 * Blender_Exit
 */
extern "C" __attribute__((visibility("default"))) void Blender_Exit(void) {
    LOGI("====> [Blender SO] Blender_Exit: shutting down...\n");
    bContext *context = g_C;
    g_C = nullptr;
    const bool had_frame = !g_first_frame_pending;
    g_first_frame_pending = false;
    if (context) {
        // Do not run the standalone WM_exit, or save user state on failed startup.
        WM_exit_ex(context, true, had_frame && !G.background);
    }
    Blender_SetNativeWindow(nullptr, 0, 0);
    LOGI("====> [Blender SO] Blender_Exit: done.\n");
}
#endif