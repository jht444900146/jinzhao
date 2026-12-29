// SPDX-License-Identifier: GPL-3.0-or-later
// New OHOS rebuild code. Shared with the desktop integration test.
#pragma once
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
        "blender/scripts/startup/zz_ohos_materials.py",
        "blender/scripts/startup/zz_ohos_workspace.py",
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
