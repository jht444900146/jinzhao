# 移植说明 / Porting notes

## 目标

把 Blender 4.5.9 的 C/C++ 核心与 Python 层，通过交叉编译适配到 HarmonyOS（arm64），
外层的窗口、输入、渲染上下接由 ArkTS 原生壳提供，最终在华为设备上运行。

## 平台与工具链

| 项 | 选择 |
|---|---|
| 目标 | HarmonyOS / OpenHarmony，arm64 |
| 编译器 | DevEco Studio 自带 clang |
| 构建 | CMake + Ninja，交叉编译工具链文件 |
| 图形 | 视口走 GL ES；后续探索接入 ArkGraphics |
| 芯片优化 | 麒麟（Kirin）SoC 专项调优 |

第三方依赖（zlib、zstd、yaml-cpp、fmt、pystring、imath、robinmap、pugixml、jpeg、tiff、
expat、minizip、png、freetype、brotli、openexr、opencolorio、openimageio、lzma）已完成
交叉编译，产物不进本仓库。

## 进度（2026-11）

- 依赖交叉编译：19/19 完成
- 应用壳与视口：可渲染、可选择、可显示材质元数据
- 已知问题：Properties 表格数值仍为 0.00 —— ArkTS `@Builder` 的按值参数被缓存，
  摘要行已正确；下一步是改为按引用传递或在刷新时重建行。

## 工作方式

移植的初版代码大量依赖 AI 辅助生成，人负责调试、验证、性能调优与全部技术决策。
所有改动都公开在本仓库，接受社区检验。

## 与上游的关系

跟随 Blender 的版本更新持续移植。每个版本对应一个上游 tag，适配补丁按版本归档，
确保任何发布版本都能从上游源码 + 本仓库补丁完整重建。
