# 0.4.0 文件来源和构建边界

1. 依据 1000005 的工程和引擎独立存档及逐项摘要复核。工程文件对应原 Jinzhao3D/，其 ZIP 的 SHA256 为 fd761476b2356bc257b2efcc173ff832cc55d0719992c1b64dc51bb0b8db7572。1705 项原始输入排除唯一预编译库 libblender.so 后，留下 1704 项。签名配置列表为空。
2. 引擎 ZIP 的 SHA256 为 25c40cd5ea4bec5e2bccec4e813aaa694e75ad83b689328d1549c30979e0e59f。归档中的 core/ 保存为 engine/，对应 full0315ab 基础源和 14 项已集成的原生替换项。保留 [prepare.cmake](native/prepare.cmake)、[EEVEE 覆盖规则](native/overlay/cancel0311.cmake) 和两份对应替换源。它们依赖专用构建目录、宿主工具位置和摘要，不可直接当作新环境的通用编译脚本。未纳入当地构建路径和日志。
3. 应用与引擎下的所有 .blend 均匹配 Blender 4.5.9 上游出厂素材。当前源码的 [系统保存](../app/entry/src/main/ets/entryability/DocumentSave0312.ets)、[打开](../app/entry/src/main/ets/entryability/DocumentImport039.ets)、[原生桥](../app/entry/src/main/cpp/napi_init.cpp) 均来自该版归档。
4. 需要先准备宿主生成器、OpenHarmony NDK 以及同一版本使用的第三方 ARM64 依赖。可从 [原生平台定义](../engine/build_files/cmake/platform/platform_ohos.cmake) 检查依赖。用同版编译的 libblender.so 放入 app/entry/libs/arm64-v8a/，再通过 DevEco Studio 打开 app。在独立副本配置本地签名。
5. [校验工具](verify.py) 以逐项字节验证源码与内置运行资源，不执行应用或模型。在 Windows 上请保留原始行尾，以免自动换行转换引发摘要变化。
