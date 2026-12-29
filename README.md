# 今朝3D 0.3.81 · 基础建模与工作区副本

今朝3D 是面向鸿蒙 PC 的免费开源三维创作工具，基于 Blender 4.5.9 开展独立移植。这个分支保留了改用「今朝3D」名称和日升色图标的首版工程。从默认立方体开始，可以沿着物体变换、网格编辑、赋材质和保存工作区这条路线阅读代码。

**Release 源码 · 1000003 · HarmonyOS PC / 2in1 · ARM64**

[版本清单](SOURCE_1000003.md) · [建模菜单](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_modeling.py) · [窗口与输入](app/entry/src/main/cpp/napi_init.cpp) · [来源说明](source-info/README.md)

## 从一个立方体开始

下面是同版程序的复测步骤。请用新建的临时场景，每一步都能单独检查。

| 操作 | 观察结果 | 对应实现 |
| --- | --- | --- |
| 在三维视图里选中立方体，依次按 `G`、`X`，移动鼠标后确认。再试一次，按 `Esc` 取消 | 第一次仅改变 X 坐标，第二次应回到确认的位置。`Ctrl+Z` 可撤销 | [原生输入队列](engine/intern/ghost/intern/GHOST_SystemOHOS.cc) |
| 按 `Ctrl+Alt+J` 打开建模菜单，进入编辑模式，选面后尝试内插、挤出或倒角 | 菜单随物体模式和编辑模式切换。编辑模式还可找到环切、桥接、细分和按距离合并 | [建模操作](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_modeling.py) · [BMesh 工具](engine/source/blender/bmesh/operators/) |
| 回到物体模式，尝试镜像、表面细分、实体化或倒角。再为网格指定材质 | 对照修改器列表和材质槽，检查操作是否作用于当前物体 | [材质分配](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_materials.py) |
| 选择「保存今朝3D工作区副本」，再选择「打开最近的今朝3D工作区」 | 确认重开后物体、材质和修改器仍在。只使用可丢弃的测试工程 | [工作区读写](app/entry/src/main/resources/rawfile/blender/scripts/startup/zz_ohos_workspace.py) |

### 两种副本入口

- 建模菜单中的 `Save New Copy` 生成一个新 `.blend` 副本，`Open Copy` 列出项目目录内可选的副本。
- 工作区菜单按 `Workspace037_日期_时间.blend` 的命名规则查找最近一次保存。文件名中的 `037` 是兼容早期副本的标记。它不会将项目目录中任意一个较新的模型当作最近工作区。

需要选择外部目录时，请先看 [0.4.10 的项目文件夹补丁](https://github.com/jht444900146/jinzhao/tree/source/0.4.10-1000087/source-info/1000104)。0.3.81 的这两个入口都围绕应用项目目录设计。

## 从 0.3.8 到 0.3.81

| 层次 | 本版变化 | 验证范围 |
| --- | --- | --- |
| 应用标识 | [应用配置](app/AppScope/app.json5)、[图标图层](app/AppScope/resources/base/media/)、启动资源、主副窗口和自有菜单统一使用今朝3D | 本地检查了应用与入口名称、5 份图像和 1,630 份运行资源。安装后的启动器显示仍需在目标设备核对 |
| 指针事件 | 鼠标与触控回调复用同一把锁内的窗口匹配结果，少做一次重复查询 | 1,024 组路由模型覆盖空窗口、子窗口、错配和回退。没有这版的实机帧耗时对照 |
| 原生引擎 | 沿用 0.3.8 同批次引擎，主要改动集中在工程、入口和运行脚本 | 发布构建的主库输入摘要与 0.3.8 相同。新环境复编结果仍需独立验证 |

若遇到拖动停顿，请记录物体面数、显示缩放、输入设备以及是移动物体还是调整窗口。对比默认立方体和高面数场景，更容易定位问题出在输入分发还是视口重绘。

## 从源码开始

从仓库外的工作目录执行以下命令。保留原始行尾，防止 Windows 检出时自动换行导致摘要不一致。

```shell
git -c core.autocrlf=false clone --single-branch --branch source/0.3.81-1000003 https://github.com/jht444900146/jinzhao.git jinzhao-0.3.81
cd jinzhao-0.3.81
python -B source-info/verify.py
```

预期输出为 `PASS 15393 source and runtime files`。[校验脚本](source-info/verify.py) 逐项读取 [SHA-256 清单](source-info/SHA256SUMS)，不启动应用，也不打开模型。若出现 `Mismatch`，先核对分支、文件行尾和本地改动。

归档包含 **13,725 个引擎文件和 1,668 个应用文件**。工程包名沿用 `com.blender.beta.app`，这是应用标识。用户可见的名称由资源和窗口代码决定。运行时请以 [app 中的启动脚本](app/entry/src/main/resources/rawfile/blender/scripts/startup/) 为准。

1. 原构建使用 DevEco SDK 26.0.1.130，兼容 HarmonyOS API 20，目标 API 24。先准备 OpenHarmony NDK、宿主生成工具和相应的 ARM64 第三方依赖，核对 [平台配置](engine/build_files/cmake/platform/platform_ohos.cmake)。
2. 在独立构建目录交叉编译本分支引擎，将同版本的 `libblender.so` 放入 `app/entry/libs/arm64-v8a/`。仓库不附预编译主库、完整依赖环境、安装包或签名资料。
3. 用 DevEco Studio 打开 [app 目录](app/)，在本地副本配置签名后构建。若要排查启动问题，先看 [ArkTS 主窗口](app/entry/src/main/ets/pages/Index.ets)、[NAPI 入口](app/entry/src/main/cpp/napi_init.cpp) 与 [窗口实现](engine/intern/ghost/intern/GHOST_WindowOHOS.cc)。

上述步骤说明原工程的组成与接入顺序。尚未在空白环境完成从源码到应用包的整链复编。

## 其他版本与许可

[0.4.0 UV 与材质](https://github.com/jht444900146/jinzhao/tree/source/0.4.0-1000005) · [0.4.10 目录授权与视口](https://github.com/jht444900146/jinzhao/tree/source/0.4.10-1000087)

今朝3D 是独立移植项目，与 Blender Foundation 无隶属或背书关系。Blender 的版权归 Blender Foundation 和贡献者所有。许可及署名详见 [GPLv3](LICENSE)、[项目声明](NOTICE)、[引擎许可](engine/COPYING) 与 [Python 许可](source-info/licenses/Python-3.11.11.txt)。

**English** · Jinzhao 3D 0.3.81 is an independent HarmonyOS port based on Blender 4.5.9. This branch contains the ARM64 source snapshot for build 1000003. Building the native engine and preparing its dependencies are separate steps.
