# 今朝3D 0.4.10 · 鸿蒙文件访问与 Vulkan 视口

今朝3D 是基于 Blender 4.5.9 的免费开源三维创作工具，面向鸿蒙 PC。这条分支保留了用于 MateBook 上机的 **1000087 调试源码**，并附有后续项目目录改进补丁。要排查保存问题，先确认自己用的是哪一组文件。

**Debug 源码 · 1000087 · HarmonyOS PC / 2in1 · ARM64**

[版本清单](SOURCE_1000087.md) · [文件夹增量](source-info/1000104/README.md) · [原生配置](source-info/configure.json) · [按文件列出的改动](source-info/features.json) · [来源说明](source-info/README.md)

## 先选对版本

| 构建号 | 用途 | 这里提供什么 |
| --- | --- | --- |
| `1000007` | 0.4.10 商店构建 | 此分支未归档该构建 |
| `1000087` | 0.4.10 真机调试基线，应用标识为 `com.dsh.blenderoh` | 检出后的 [app](app/) 与 [engine](engine/) 直接对应此版 |
| `1000104` | 在 1000087 上改进本机项目目录、授权和保存流程 | [12 项源文件变动](source-info/1000104/files104.patch) 单独存放，需在独立副本中应用 |

## 保存与打开

普通保存、另存为和导出副本有不同的用途。**需要继续编辑同一个工程时，先确认窗口中的当前文件路径。** 写出一份副本后，原工程可能仍保持原有路径和修改状态。

| 使用情形 | 1000087 基线 | 应用 1000104 增量后建议检查 |
| --- | --- | --- |
| 第一次保存 | 能打开文件浏览器，但 Home、Desktop 等位置可能无法进入或新建目录 | 先在应用内项目目录创建 `test-a`，将默认立方体保存为 `cube.blend` |
| 保存到电脑指定目录 | [另存副本到鸿蒙文件](app/entry/src/main/ets/entryability/DocumentSave0312.ets) 需要系统选择器 | 在文件浏览器左侧 System 选择本机文件夹，按系统提示授权。授权后在该目录中建立测试子目录 |
| 再次保存 | 检查普通 Save 与导出副本各自使用的路径 | 移动物体后按 `Ctrl+S`，关闭并重开同一路径，核对坐标。切换默认目录不应搬移现有文件 |
| 取消或重启 | [打开文件](app/entry/src/main/ets/entryability/DocumentImport039.ets) 与保存桥分别处理 | 取消选择时原工程应保留。重启后另测目录授权是否仍有效、系统文件管理器能否看到文件 |

排查时可以按这条路径追踪一次操作。

1. [工作区副本](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_workspace.py) 和 [导入文档](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_imports0310.py) 走不同的入口。[图像保护逻辑](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_paint_save0313.py) 还会检查未保存的图像修改。
2. [原生文件管理](engine/source/blender/windowmanager/intern/wm_files.cc) 处理场景文件与工作路径。[NAPI 桥](app/entry/src/main/cpp/napi_init.cpp) 连接原生层和鸿蒙宿主。
3. 从 [应用入口](app/entry/src/main/ets/entryability/EntryAbility.ets) 跟踪系统文档接口。若故障发生在选目录之前，建议先复测应用内目录，再检查外部授权。

1000104 完成了 ARM64 编译、链接、调试构建和桌面合成工程重开验证。以上检查表用于在目标设备复测。外部目录授权、重启后恢复和系统文件管理器可见性仍需分别确认。

## 视口与性能

| 技术问题 | 从哪里看 | 如何判断 |
| --- | --- | --- |
| 设备支持哪些能力 | [设备初始化](engine/source/blender/gpu/vulkan/vk_device.cc) | 记录实际可用与启用的特性，避免仅按芯片名推断 |
| 贴图读写是否正确 | [数据转换](engine/source/blender/gpu/vulkan/vk_data_conversion.cc) · [缓冲区更新](engine/source/blender/gpu/vulkan/vk_buffer.cc) | 比较不同行跨度的输入、读回图像与非一致内存上的可见性 |
| 移动与重绘是否连贯 | [即时绘制](engine/source/blender/gpu/vulkan/vk_immediate.cc) · [批次绘制](engine/source/blender/gpu/vulkan/vk_batch.cc) · [提交](engine/source/blender/gpu/vulkan/vk_device_submission.cc) | 固定窗口、几何量和材质，分别记录轻场景与高面数场景的中位数和长帧 |
| 首次启动与后续启动为何不同 | [管线缓存](engine/source/blender/gpu/vulkan/vk_pipeline_pool.cc) | 缓存按构建与设备环境区分。首次重建与已有缓存的运行应分开统计 |

**1000087 的实机记录。** 一台 MateBook 完成覆盖升级，应用版本回读正确，原生引擎完成首帧，前 3 次画面呈现均返回成功。该机当次报告 Vulkan 1.2.309，未开启动态渲染扩展。这组结果能确认启动和显示路径，不足以计算帧率提升或 Cycles 出图加速比。

## 获取和验证源码

从仓库外的工作目录执行以下命令。保留原始行尾，防止 Windows 检出时自动换行导致摘要不一致。

```shell
git -c core.autocrlf=false clone --single-branch --branch source/0.4.10-1000087 https://github.com/jht444900146/jinzhao.git jinzhao-0.4.10
cd jinzhao-0.4.10
python -B source-info/verify.py
```

预期输出为 `PASS 15431 source and runtime files`。[校验脚本](source-info/verify.py) 逐项读取 [SHA-256 清单](source-info/SHA256SUMS)，不启动应用，也不打开模型。若出现 `Mismatch`，先核对分支、文件行尾和本地改动。

基线包含 **13,725 个引擎文件和 1,706 个应用文件**。原生层保留 65 个编译覆盖文件及同批 EEVEE 源文件，应用脚本以 [app 运行目录](app/entry/src/main/resources/rawfile/blender/scripts/startup/) 为准。

### 单独复现 1000104

先在刚检出且校验通过的**独立副本**中执行。第一条只检查补丁能否应用，第二条会修改当前副本。

```shell
git apply --check -p1 source-info/1000104/files104.patch
git apply -p1 source-info/1000104/files104.patch
```

随后按 [增量摘要](source-info/1000104/SHA256SUMS) 核对变动文件，将 `vk_pipeline_pool.cc` 的编译定义 `JINZHAO_VK_CACHE_BUILD` 调整为 `1000104`。基线校验表只适用于打补丁前。详细步骤见 [增量说明](source-info/1000104/README.md)。

### 编译边界

1. 原构建使用 DevEco SDK 26.0.1.130，兼容 HarmonyOS API 20，目标 API 24。先准备 OpenHarmony NDK、宿主生成工具和相应的 ARM64 第三方依赖，核对 [平台配置](engine/build_files/cmake/platform/platform_ohos.cmake)。
2. 在独立构建目录交叉编译本分支引擎，将同版本的 `libblender.so` 放入 `app/entry/libs/arm64-v8a/`。仓库不附预编译主库、完整依赖环境、安装包或签名资料。
3. 用 DevEco Studio 打开 [app 目录](app/)，在本地副本配置签名后构建。若要排查启动问题，先看 [ArkTS 主窗口](app/entry/src/main/ets/pages/Index.ets)、[NAPI 入口](app/entry/src/main/cpp/napi_init.cpp) 与 [窗口实现](engine/intern/ghost/intern/GHOST_WindowOHOS.cc)。

上述步骤说明原工程的组成与接入顺序。尚未在空白环境完成从源码到应用包的整链复编。

- 先读 [构建参数](source-info/configure.json) 中的宿主与目标设置，再核对 [单元编译定义](source-info/features.json)。宿主阶段需要 `datatoc`、`glsl_preprocess`、`makesdna`、`makesrna`。原生主库使用 Release 优化，DevEco 的应用封装为 default 产品的 debug 构建。
- 部分功能在后续静态库替换与链接时启用。只执行基线 CMake 参数无法重建所有增量，请结合 [依赖与链接说明](source-info/README.md) 核对。EEVEE 覆盖已进入这份源树。

## 其他版本与许可

[0.3.81 基础建模](https://github.com/jht444900146/jinzhao/tree/source/0.3.81-1000003) · [0.4.0 UV 与材质](https://github.com/jht444900146/jinzhao/tree/source/0.4.0-1000005)

今朝3D 是独立移植项目，与 Blender Foundation 无隶属或背书关系。Blender 的版权归 Blender Foundation 和贡献者所有。许可及署名详见 [GPLv3](LICENSE)、[项目声明](NOTICE)、[引擎许可](engine/COPYING) 与 [Python 许可](source-info/licenses/Python-3.11.11.txt)。

**English** · Jinzhao 3D 0.4.10 is an independent HarmonyOS port based on Blender 4.5.9. This branch contains the ARM64 source snapshot for build 1000087. Building the native engine and preparing its dependencies are separate steps.
