# 今朝 · Jinzhao

> 把 Blender 带到鸿蒙。

今朝（Jinzhao）是基于 [Blender](https://www.blender.org/) 4.5.9 源码的 **HarmonyOS / OpenHarmony 原生移植**，目标是在华为设备上提供与桌面版一致的建模、材质与视口操作体验。

- 平台：HarmonyOS / OpenHarmony（arm64），针对麒麟（Kirin）芯片做性能调优
- 上游：Blender 4.5.9，后续跟随 Blender 新版本持续移植
- 许可：GPLv3（见 `LICENSE`）
- 状态：**移植进行中，尚未对外发布**

本项目不是 Blender 官方项目，与 Blender Foundation 没有隶属或背书关系。

## 当前进度

已完成的基础模块：

- 视口渲染与相机操作
- 对象选择与变换（`SEL_VALS` 显示对象、网格、顶点/面数）
- 材质与纹理元数据显示（MatA / MatB 的 texture 字段）
- Properties 摘要行（如 `SEL CubeA X=-2.50 Mesh=Cube V=8 F=6`）

进行中与待办：

| 项 | 状态 |
|---|---|
| Properties 表格数值仍显示 0.00（ArkTS `@Builder` 按值参数被缓存） | 进行中 |
| 图像纹理采样与 GL 上传 | 待办 |
| 对象修改写回 `.blend` | 待办 |
| 大文件性能与回归测试 | 待办 |
| 麒麟芯片专项调优、接入 ArkGraphics | 探索中 |

## 构建

首个公开版本完成后，这里会补充完整的构建步骤（DevEco Studio、NDK、交叉编译依赖链）。
在此之前，仓库只包含移植说明与适配补丁，不提供可安装包。

## 开源与合规

- 本项目以 **GPLv3** 发布，包含全部 HarmonyOS 适配补丁与平台优化；
- 每个发布版本都会提供完整对应源码；
- Blender 源码版权归 Blender Foundation 及贡献者所有，详见 `NOTICE`。

## English

**Jinzhao** is a native HarmonyOS / OpenHarmony port of Blender 4.5.9.
It is a work in progress and not yet released. Licensed under GPLv3.
Not affiliated with or endorsed by the Blender Foundation.

## 联系

GitHub: [@jht444900146](https://github.com/jht444900146)
