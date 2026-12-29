# 今朝3D 0.4.0 · 建模、UV 与材质

今朝3D 是面向鸿蒙 PC 的免费开源三维创作工具，基于 Blender 4.5.9 开展独立移植。本版把建模、UV、外部贴图、选中网格导出和系统文件选择串到同一套工作区中。这里归档的是 0.4.0 后一次发布构建 **1000005**，初版 1000004 不在本分支内。

**Release 源码 · 1000005 · HarmonyOS PC / 2in1 · ARM64**

[版本清单](SOURCE_1000005.md) · [应用工程](app/) · [运行脚本](app/entry/src/main/resources/rawfile/blender/scripts/startup/) · [原生构建输入](source-info/native/) · [来源说明](source-info/README.md)

## 用同一台收音机看两个工作区

> 两张图均来自 Windows 桌面 Blender 5.0.0 的独立演示会话，加载了 1000005 的 14 个启动脚本和顶栏菜单代码。收音机为自建演示模型，图片保留 1920 × 1080 原始尺寸。它们用来说明操作布局，鸿蒙真机的显示和性能仍需单独验证。

![桌面演示。橙色收音机外壳处于物体模式，右侧显示倒角与加权法向修改器](docs/0.4.0/radio-modeling.png)

**第一步，先看轮廓。** 在 Layout 中选中橙色外壳，右侧能同时查看倒角宽度、分段数和法向设置。检查转角高光时，可以先隐藏倒角再恢复，观察变化是否只落在预期边缘。[建模菜单](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_modeling.py) 和 [阵列工具](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_array.py) 分别对应外壳编辑与重复部件布置。

![桌面演示。左侧为收音机的 UV 岛，右侧为选中的机身网格，最右侧为数据属性](docs/0.4.0/radio-uv.png)

**第二步，对照平面与立体。** 切到 UV Editing，右侧选择机身的面，在左侧核对对应的 UV 岛。大块平面和窄边条分开后，接入一张外部贴图，检查边缘接缝和图案方向。可从 [原生 UV 编辑器](engine/source/blender/editors/uvedit/)、[智能投影](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_project0310.py) 和 [纹理设置](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_texture0310.py) 跟踪后续处理。

## 从 0.3.81 到 0.4.0

| 工作环节 | 当前分支可以查到的实现 | 推荐复测 |
| --- | --- | --- |
| 网格与重复部件 | [网格建模](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_modeling.py)、[沿曲线排列](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_curve_array.py) | 先在新立方体上倒角，再调阵列数量，撤销并检查原网格 |
| 材质与贴图 | [材质分配](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_materials.py)、[贴图映射](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_map0310.py) | 两个面分别赋材质，接入外部图像，保存后重开并检查路径 |
| 模型交换 | [选中网格导出与重导入](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_exchange0312.py) 包含 OBJ、STL 分支 | 只选一个网格导出。重导入时比较尺寸、朝向和面数，OBJ 另核对材质与 UV |
| 工程与系统文件 | [导入桥接](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_imports0310.py)、[系统打开](app/entry/src/main/ets/entryability/DocumentImport039.ets)、[另存副本](app/entry/src/main/ets/entryability/DocumentSave0312.ets) | 分别测试选择目录、取消和保存副本。重新打开后核对工作文件路径与未保存标记 |
| 渲染结果 | [另存渲染结果](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_render_copy.py) 包含 PNG 和单层 OpenEXR 路径 | 选择 Render Result 槽位后另存为新文件，核对尺寸、通道与透明区域 |

### 当前限制

- 这个构建关闭了快速曲面和 UV 棋盘快捷入口。常规网格编辑、UV 展开和外部贴图仍可从对应工作区检查。
- 图片打包、解包、部分绘制快捷操作和自动重新内嵌受到限制。修改已有内嵌图像后可能无法直接保存或关闭。复测请用临时工程，先保留原始图像与模型副本。
- 本地完成了发布构建输入核对和桌面脚本回放，检查了 1,661 个运行资源、19 个保留操作与 4 个关闭操作。这个构建没有相应的鸿蒙设备渲染耗时数据。系统选择器、窗口拖动和重启后文件可见性需在目标机检查。

## 从源码开始

从仓库外的工作目录执行以下命令。保留原始行尾，防止 Windows 检出时自动换行导致摘要不一致。

```shell
git -c core.autocrlf=false clone --single-branch --branch source/0.4.0-1000005 https://github.com/jht444900146/jinzhao.git jinzhao-0.4.0
cd jinzhao-0.4.0
python -B source-info/verify.py
```

预期输出为 `PASS 15433 source and runtime files`。[校验脚本](source-info/verify.py) 逐项读取 [SHA-256 清单](source-info/SHA256SUMS)，不启动应用，也不打开模型。若出现 `Mismatch`，先核对分支、文件行尾和本地改动。

归档含 **13,725 个引擎文件、1,704 个应用文件及 4 个附加构建输入**。工程标识为 `com.blender.beta.app`。应用运行时使用 [app 中的脚本](app/entry/src/main/resources/rawfile/blender/scripts/startup/)，修改引擎目录中的同名脚本不会自动更新这些资源。

1. 原构建使用 DevEco SDK 26.0.1.130，兼容 HarmonyOS API 20，目标 API 24。先准备 OpenHarmony NDK、宿主生成工具和相应的 ARM64 第三方依赖，核对 [平台配置](engine/build_files/cmake/platform/platform_ohos.cmake)。
2. 在独立构建目录交叉编译本分支引擎，将同版本的 `libblender.so` 放入 `app/entry/libs/arm64-v8a/`。仓库不附预编译主库、完整依赖环境、安装包或签名资料。
3. 用 DevEco Studio 打开 [app 目录](app/)，在本地副本配置签名后构建。若要排查启动问题，先看 [ArkTS 主窗口](app/entry/src/main/ets/pages/Index.ets)、[NAPI 入口](app/entry/src/main/cpp/napi_init.cpp) 与 [窗口实现](engine/intern/ghost/intern/GHOST_WindowOHOS.cc)。

上述步骤说明原工程的组成与接入顺序。尚未在空白环境完成从源码到应用包的整链复编。

[准备阶段](source-info/native/prepare.cmake) 和 [EEVEE 覆盖规则](source-info/native/overlay/cancel0311.cmake) 记录了原构建的目录、宿主工具和输入摘要要求。请先核对路径与源文件版本，避免重复应用已有改动。

## 其他版本与许可

[0.3.81 基础建模](https://github.com/jht444900146/jinzhao/tree/source/0.3.81-1000003) · [0.4.10 目录授权与视口](https://github.com/jht444900146/jinzhao/tree/source/0.4.10-1000087)

今朝3D 是独立移植项目，与 Blender Foundation 无隶属或背书关系。Blender 的版权归 Blender Foundation 和贡献者所有。许可及署名详见 [GPLv3](LICENSE)、[项目声明](NOTICE)、[引擎许可](engine/COPYING) 与 [Python 许可](source-info/licenses/Python-3.11.11.txt)。

**English** · Jinzhao 3D 0.4.0 is an independent HarmonyOS port based on Blender 4.5.9. This branch contains the ARM64 source snapshot for build 1000005. Building the native engine and preparing its dependencies are separate steps.
