# 0.3.81 文件来源和构建边界

1. 0.3.81 发布输入以 1669 项基线清单加 20 个同路径替换项确定，按原始 SHA256 提取，排除了唯一预编译文件 libblender.so。相同摘要的公用文件直接复用，未采用开发者 IDE 中可能修改过的签名设置。实际保留 1668 个应用文件，包含 NAPI 桥、ArkTS、运行脚本、图标、Python 资源和工程配置。版本为 1000003。
2. Release 验证中 0.3.8 和 0.3.81 的未剥离原生输入具有相同的 SHA256 值 a0fdbd079d24366465dbd7497f10f750838e94ecadb3b4ee03df3c93247093df。故保留 038t 同批引擎归档的完整 13725 个文件，归档摘要为 f5d5cc504d997ea0b4ada164fc3512fe75fd8ea39ee0a818c92ce437b4f3ec31。没有用后续开发版引擎替代。保留同批源码不证明原构建的全部外部依赖可复原。
3. 本地工程中的所有 .blend 文件均按摘要确认来自上游 Blender 4.5.9 出厂素材。未纳入用户模型、工作目录、构建日志、安装包或签名凭据。
4. 请先定位 [原生平台定义](../engine/build_files/cmake/platform/platform_ohos.cmake)、[启动桥](../app/entry/src/main/cpp/napi_init.cpp) 和 [工程主窗口](../app/entry/src/main/ets/pages/Index.ets)。复建时需准备宿主生成器、OpenHarmony NDK 和相容的第三方 ARM64 依赖。将正确构建的主库放入 app/entry/libs/arm64-v8a/，再在 DevEco Studio 打开 app。任何签名均应在个人副本中单独配置。
5. [校验工具](verify.py) 检查逐项字节，不运行模型、应用或脚本。若 Windows 检出时自动转换换行，请先使用保留原始行尾的独立检出副本。
