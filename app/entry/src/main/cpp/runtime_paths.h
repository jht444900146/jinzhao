// SPDX-License-Identifier: GPL-3.0-or-later
// New OHOS rebuild code. Shared with the desktop integration test.
#pragma once
#include <cerrno>
#include <cstdlib>
#include <string>
#include <sys/stat.h>
#include <unistd.h>

namespace ohos_runtime {
inline std::string configure(const std::string &files)
{
    // Blender appdir uses FILE_MAX=1024. Reject ambiguous path-list separators.
    if (files.empty() || files[0] != '/' || files.back() == '/' ||
        files.size() > 900 || files.find(':') != std::string::npos ||
        files.find('\0') != std::string::npos || files.find("//") != std::string::npos ||
        (files + "/").find("/../") != std::string::npos ||
        (files + "/").find("/./") != std::string::npos) {
        return "Invalid application files directory";
    }
    const char *required[] = {
        "blender/datafiles/colormanagement/config.ocio",
        "blender/datafiles/fonts/Inter.woff2",
        "blender/datafiles/fonts/DejaVuSansMono.woff2",
        "blender/scripts/modules/bpy/__init__.py",
        "blender/scripts/modules/bpy_types.py",
        "blender/scripts/startup/bl_ui/__init__.py",
        "blender/scripts/startup/zz_ohos_modeling.py",
        "blender/scripts/startup/zz_ohos_paint_save0313.py",
        "blender/scripts/startup/zz_ohos_render_copy.py",
        "blender/scripts/startup/zz_ohos_materials.py",
        "blender/scripts/startup/zz_ohos_workspace.py",
        "blender/scripts/startup/zz_ohos_exchange0312.py",
        "blender/scripts/startup/zz_ohos_array.py",
        "blender/scripts/startup/zz_ohos_curve_array.py",
        "blender/scripts/startup/zz_ohos_uv0310.py",
        "blender/scripts/startup/zz_ohos_image0310.py",
        "blender/scripts/startup/zz_ohos_texture0310.py",
        "blender/scripts/startup/zz_ohos_project0310.py",
        "blender/scripts/startup/zz_ohos_imports0310.py",
        "blender/scripts/startup/zz_ohos_map0310.py",
        "blender/scripts/addons_core/cycles/__init__.py",
        "blender/scripts/addons_core/cycles/camera.py",
        "blender/scripts/addons_core/cycles/engine.py",
        "blender/scripts/addons_core/cycles/operators.py",
        "blender/scripts/addons_core/cycles/osl.py",
        "blender/scripts/addons_core/cycles/presets.py",
        "blender/scripts/addons_core/cycles/properties.py",
        "blender/scripts/addons_core/cycles/ui.py",
        "blender/scripts/addons_core/cycles/version_update.py",
        "python_home/lib/python3.11/encodings/__init__.py",
        "python_home/lib/python3.11/encodings/utf_8.py",
        "python_home/lib/python3.11/os.py",
        "python_home/lib/python3.11/site.py",
    };
    for (const char *rel : required) {
        const auto path = files + "/" + rel;
        struct stat info{};
        if (stat(path.c_str(), &info) != 0 || !S_ISREG(info.st_mode) ||
            info.st_size <= 0 || access(path.c_str(), R_OK) != 0) {
            return std::string("Missing or unreadable: ") + rel;
        }
    }
    // Blender 4.5 checks TMP before TMPDIR on Unix. Keep both in the app sandbox.
    // If the cache directory is unavailable, retain Blender's existing fallback.
    const std::string runtime_temp = files + "/blender-runtime-temp";
    struct stat tmp_info {};
    if ((mkdir(runtime_temp.c_str(), 0700) == 0 || errno == EEXIST) &&
        lstat(runtime_temp.c_str(), &tmp_info) == 0 && S_ISDIR(tmp_info.st_mode) &&
        access(runtime_temp.c_str(), W_OK | X_OK) == 0) {
        // setenv can invalidate pointers from getenv. Save the value before either write.
        const char *old_tmp = getenv("TMP");
        const bool had_tmp = old_tmp != nullptr;
        const std::string saved_tmp = had_tmp ? old_tmp : "";
        if (setenv("TMP", runtime_temp.c_str(), 1) != 0) {
            return "无法设置今朝3D临时目录";
        }
        if (setenv("TMPDIR", runtime_temp.c_str(), 1) != 0) {
            // POSIX leaves TMPDIR unchanged on failure. Restore TMP including unset/empty.
            const int restored = had_tmp ? setenv("TMP", saved_tmp.c_str(), 1) : unsetenv("TMP");
            if (restored != 0) {
                return "Cannot set TMPDIR or restore TMP";
            }
            return "无法设置今朝3D临时目录";
        }
    }
    const auto root = files + "/blender";
    const auto home = files + "/python_home";
    const auto lib = home + "/lib/python3.11";
    // BPY uses isolated PyConfig. BLENDER_SYSTEM_PYTHON sets config.home even
    // when CPython deliberately ignores the PYTHON* environment variables.
    const struct { const char *key; std::string value; } vars[] = {
        {"BLENDER_OHOS_ROOT", root}, {"BLENDER_SYSTEM_RESOURCES", root},
        {"BLENDER_SYSTEM_DATAFILES", root + "/datafiles"},
        {"BLENDER_SYSTEM_SCRIPTS", root + "/scripts"},
        {"BLENDER_SYSTEM_PYTHON", home}, {"PYTHONHOME", home},
        {"PYTHONPATH", lib + ":" + lib + "/lib-dynload"},
        {"PYTHONDONTWRITEBYTECODE", "1"}, {"PYTHONNOUSERSITE", "1"}
    };
    for (const auto &var : vars) {
        if (setenv(var.key, var.value.c_str(), 1) != 0) {
            return std::string("Cannot set ") + var.key;
        }
    }
    return {};
}
} // namespace ohos_runtime
