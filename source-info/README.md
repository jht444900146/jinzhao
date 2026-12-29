# 1000087 源码与原生构建范围

## 可核对内容

- 原生引擎基础源码来自 Blender 4.5.9，原始 blender-4.5.9.tar.xz SHA256 为 b2cde47870236c8b44ee7ee476e141fde05f70dabc88d52f7c2fc251e44ce4f9。已进入移植构建的基础文件和增量源在 engine 中可直接浏览。engine/ohos_port.json 只描述早期移植层，不替代当前清单。
- 实际打包使用的 ArkTS、NAPI、应用元数据和 Python 脚本均在 app。内置 Python 3.11.11 来自归档 Python-3.11.11.tar.xz，原压缩包 SHA256 为 2a9920c7a0cd236de33644ed980a13cbbc21058bfdc528febb6081575ed73be3。许可见 [Python](licenses/Python-3.11.11.txt) 与 [Blender](../engine/doc/license/)。
- [编译设置](configure.json) 以参数数组保留历史 CMake 主机工具阶段和目标基线，去除本机路径、专用的宿主生成器锁和原源码覆盖入口。[增量特性](features.json) 记录 66 项原生源文件最终摘要和可还原的 27 项按单元编译定义。清单来自构建输入和工具链命令，不包含构建输出。

## 继续构建所需环境

1. 原工程使用 DevEco SDK 26.0.1.130，HarmonyOS 目标 6.1.1 API 24，兼容 6.0.0 API 20，ARM64，2in1。原生引擎为 Release 优化，应用封装为 default 产品 debug 构建。
2. 配置参数中的 {ROOT} 指仓库根，{BUILD} 指独立构建根，{OHOS_NDK} 指本地 SDK 的 openharmony/native，{PYTHON} 指宿主 Python 可执行文件。{DEPS} 下需要 llvm-mingw、usr 中的目标依赖以及 src 下的 Shaderc。{EXTRA} 下需要自行构建的 GMP、TBB、OpenSubdiv，完整路径形式见 configure.json。工具链与这些库的二进制不随仓库分发。
3. 先用 host 参数构建宿主 datatoc、glsl_preprocess、makesdna、makesrna。历史构建把这四个宿主程序放在目标构建树 host-tools。再以 target 为基础配置 ARM64 的 CMake/Ninja 工程。原 EEVEE 的替代编译源已放回对应源码路径，不要重复应用覆盖。
4. 原主库还对已编译的归档执行单元替换。基线中的 Bullet、QuadriFlow、IK Solver、iTaSC 虽关闭，后续增量有启用，按单元编译开关和额外静态链接输入需要单独接续。原生缓存编号为 1000087。Cycles 没有可用降噪器时禁用辅助输出。未将历史增量链接等价变换为全量 CMake 配置，configure.json 不能单独复现最终主库。
5. 本次基准原生 libblender.so 的 SHA256 为 d82ae3fe7f8ed9425f005cdb8a59373ecd32e32e502c1420d517f967f7e4e600。将自行编译并验证的同 ABI 引擎放入 app/entry/libs/arm64-v8a/，使用 DevEco Studio 打开 app，配置本人的调试环境后再组包。请勿提交签名配置。

## 验证边界

[逐项校验](verify.py) 只检查源文件与运行资源。原生依赖准备、编译、链接及鸿蒙真机行为需要在具备对应本地工具链的环境中另测。普通另存为和系统导出是两条独立入口，本版尚有保存体验待改进。
