# MediaPipe GPU 版构建交接文档

## 1. 文档信息

| 项目 | 内容 |
| --- | --- |
| 交接日期 | 2026-08-11 |
| 项目 | Unitree G1 上的 MediaPipe 0.10.9 GPU wheel 构建与验证 |
| 当前状态 | 构建、隔离安装、GPU 验证和性能对比均已完成 |
| 最终结论 | GPU 版达到后续分阶段接入条件，但尚未接入正式 HandRecognition |
| 机器人连接 | WiFi：`ssh unitree@192.168.10.98` |
| 不再使用的连接 | 有线地址 `192.168.123.164`，连接不稳定 |

SSH 密码不写入交接文档，应通过现有的独立凭据渠道获取。

## 2. 最终结果摘要

本次已经在 G1 的 ARM64 目标环境中完成 MediaPipe GPU 版原生隔离构建。实际完成的方案不是 Docker 交叉编译，而是在机器人本机使用隔离源码、虚拟环境、固定版本工具链和独立 Bazel 缓存进行构建。这样生成的二进制直接匹配机器人的 AArch64、EGL/GLES 和 NVIDIA Tegra Orin 运行环境。

最终 wheel：

`mediapipe-0.10.9+g1gpu-cp38-cp38-linux_aarch64.whl`

| 项目 | 结果 |
| --- | --- |
| 文件大小 | `33,293,445` 字节 |
| SHA-256 | `46f43944d9f191e8e7e502349add19aecd973fb3f98b95bbcb6b2fc222be6f01` |
| Python ABI | `cp38-cp38` |
| 平台 | `linux_aarch64` |
| MediaPipe 版本 | `0.10.9+g1gpu` |
| GPU 支持 | 已包含 EGL、GLES 和 TensorFlow Lite GPU delegate |

机器人端最终产物：

`/home/unitree/mediapipe_gpu_build_0_10_9/artifacts/mediapipe-0.10.9+g1gpu-cp38-cp38-linux_aarch64.whl`

电脑端最终备份：

`C:/Users/31132/Desktop/G1/mediapipe/GPU构建产物备份_20260811/mediapipe-0.10.9+g1gpu-cp38-cp38-linux_aarch64.whl`

## 3. 工作范围与安全边界

本次完成了：

- 建立完全独立的 MediaPipe GPU 构建目录。
- 固定并校验源码、Python、Bazel、Protoc 和 Python 打包依赖版本。
- 制作两个可复现的源码补丁，并通过 MediaPipe 源码树应用。
- 单独验证原来失败的 binary graph 目标。
- 完成整个 GPU wheel 构建。
- 检查 wheel 架构、ABI、版本、GPU 符号、动态库依赖和运行路径。
- 将 wheel 复制回电脑并重新核对 SHA-256。
- 将 GPU 版隔离安装到机器人独立目录。
- 验证默认环境仍然导入原 CPU 版。
- 运行无相机、无动作 GPU 冒烟测试。
- 使用 `tegrastats` 确认 NVIDIA GPU 确实产生负载。
- 使用相同视频、模型和参数完成 CPU/GPU 公平对比。
- 完成 1000 帧 GPU 稳定性测试。

本次没有执行：

- 没有卸载或覆盖机器人原有 CPU 版 MediaPipe。
- 没有把 GPU wheel 安装进系统 Python 或用户全局 site-packages。
- 没有修改正式 HandRecognition。
- 没有修改正式启动配置或开机启动链。
- 没有打开或接管机器人相机。
- 没有调用机器人动作逻辑。
- 没有停止正式主程序。

## 4. 固定构建环境

| 项目 | 固定值 |
| --- | --- |
| 目标架构 | ARM64/AArch64 |
| 目标 GPU | NVIDIA Tegra Orin 集成 GPU |
| 内核 | Linux `5.10.104-tegra` |
| Python | `3.8.10` |
| MediaPipe | `0.10.9` |
| MediaPipe 源码提交 | `4237b765ce95af0813de4094ed1e21a67bad2a5f` |
| Bazel | `6.1.1` |
| Protoc | `3.19.1` |
| NumPy | `1.24.4` |
| Protobuf Python 包 | `3.20.3` |
| setuptools | `75.3.2` |
| packaging | `24.2` |
| wheel | `0.45.1` |
| GPU 编译开关 | `MEDIAPIPE_DISABLE_GPU=0` |
| OpenCV 构建方式 | 源码静态构建，`--define=OPENCV=source` |

系统自带 `/usr/bin/protoc` 是 3.6.1，不能用于本次构建。构建脚本显式使用：

`/home/unitree/mediapipe_gpu_build_0_10_9/protoc/bin/protoc`

系统 Python 中原有的包没有被替换；构建依赖安装在专用虚拟环境中。

## 5. 目录与文件位置

### 5.1 机器人端

构建根目录：

`/home/unitree/mediapipe_gpu_build_0_10_9`

| 子目录 | 用途 |
| --- | --- |
| `source` | MediaPipe 0.10.9 源码及已应用补丁 |
| `venv` | Python 3.8 隔离构建环境 |
| `bin` | 固定的 Bazel 及包装器 |
| `protoc` | Protoc 3.19.1 ARM64 |
| `tmp` | 隔离临时目录 |
| `bazel_cache` | Bazel 输出及外部仓库缓存 |
| `repository_cache` | Bazel 下载缓存 |
| `logs` | 构建日志 |
| `artifacts` | 最终 wheel 与 SHA-256 |
| `test_data` | 测试脚本、模型、视频和测试结果 |

GPU 运行时隔离安装目录：

`/home/unitree/mediapipe_gpu_runtime`

原 CPU 版目录：

`/home/unitree/.local/lib/python3.8/site-packages/mediapipe`

### 5.2 电脑端

构建脚本和补丁：

`C:/Users/31132/Desktop/G1/mediapipe/gpu_build_tools`

最终产物、日志和测试结果备份：

`C:/Users/31132/Desktop/G1/mediapipe/GPU构建产物备份_20260811`

详细过程记录：

`C:/Users/31132/Desktop/G1/mediapipe/MediaPipe_GPU版编译暂停记录_20260811.md`

## 6. 已制作的补丁

### 6.1 rules_foreign_cc Python 运行时补丁

文件：

- `rules_foreign_cc_0_9_0_py_runtime_files.diff`
- `mediapipe_0_10_9_rules_foreign_cc_workspace.diff`

原问题发生在 `rules_foreign_cc 0.9.0` 自举 Ninja 时。该版本无条件把 `py3_runtime.files` 传入 `depset(transitive=...)`，但当前 ARM64 Bazel Python 平台运行时返回的 `files` 可以为 `None`，因此出现：

```text
Error in depset: at index 0 of transitive,
got element of type NoneType, want depset
```

补丁处理了两种 Bazel `PyRuntimeInfo`：

- 存在 `interpreter` 文件时，使用 `interpreter`，并且只在 `files` 非空时加入 `depset`。
- 平台运行时不存在 `interpreter` 文件时，改用 `interpreter_path`，不再向 `depset` 传入 `None`。

MediaPipe 的 `WORKSPACE` 使用以下机制应用补丁：

```python
http_archive(
    # 其他固定参数省略
    patch_args = ["-p1"],
    patches = [
        "@//third_party:rules_foreign_cc_0_9_0_py_runtime_files.diff",
    ],
)
```

这项修改是源码级、可复现的，不依赖手工修改 Bazel 缓存中的临时文件。

### 6.2 OpenCV ARM64 Carotene 链接补丁

文件：

`mediapipe_0_10_9_opencv_carotene_aarch64.diff`

第一次成功生成的 wheel 在导入时出现 `carotene_o4t::rgb2hsv` 未定义符号。调查确认 OpenCV 已生成 `libtegra_hal.a`，但最终 `_framework_bindings` 链接参数没有包含该库。

补丁执行两项修改：

- 仅在 Bazel `cpu=aarch64` 时把 `libtegra_hal.a` 加入 OpenCV 静态输出库。
- 设置 `OPENCV_3P_LIB_INSTALL_PATH=lib`，使 Carotene 库进入 `rules_foreign_cc` 声明的标准库目录。

最终链接参数中已出现 `libtegra_hal.a`，wheel 中未解析的 `carotene_o4t` 符号数量为 `0`。

### 6.3 补丁应用脚本

`apply_mediapipe_gpu_build_patches.sh` 会：

- 把补丁安装到 MediaPipe 源码树的 `third_party` 目录。
- 检查补丁是否已经应用，避免重复打补丁。
- 修改 `WORKSPACE` 和 `third_party/BUILD`。
- 对关键补丁内容进行断言，缺失时直接失败。

## 7. 构建问题与处理过程

| 阶段 | 问题 | 处理结果 |
| --- | --- | --- |
| 初始构建 | 系统 Protoc 3.6.1 不支持所需的 proto3 optional | 使用隔离的 Protoc 3.19.1 |
| binary graph | `rules_foreign_cc` 把 `None` 传给 `depset` | 制作 Python 运行时补丁并通过 `WORKSPACE` 应用 |
| 完整构建 | `packaging 20.3` 与 `setuptools 75.3.2` 不兼容 | 构建虚拟环境固定 `packaging==24.2` |
| 初版 wheel 导入 | OpenCV Carotene 未定义符号 | 为 AArch64 补入 `libtegra_hal.a` |
| 最终构建 | 完整构建和导入均通过 | 接受第 7 次构建产物 |

关键构建尝试：

- 第 4 次：单独 binary graph 目标通过，证明 `NoneType` 问题已经解决。
- 第 5 次：完整构建进入 OpenCV/Ninja，随后暴露 Python `packaging` 兼容问题。
- 第 6 次：wheel 构建成功，但导入发现 Carotene 未定义符号；该 wheel 不可使用。
- 第 7 次：应用 Carotene 补丁后完整构建、导入和二进制检查全部通过；这是最终有效产物。

最终构建日志：

`GPU构建产物备份_20260811/build_attempt7_opencv_carotene_fixed_gpu_wheel.log`

## 8. 定点目标验证

在启动耗时较长的完整 wheel 构建前，单独重跑了原失败目标：

`mediapipe/modules/face_detection/face_detection_short_range_cpu.binarypb`

核心 Bazel 参数：

```bash
bazel build \
  --compilation_mode=opt \
  --copt=-DNDEBUG \
  --action_env="PYTHON_BIN_PATH=/home/unitree/mediapipe_gpu_build_0_10_9/venv/bin/python" \
  --copt=-DTFLITE_GPU_EXTRA_GLES_DEPS \
  --copt=-DMEDIAPIPE_OMIT_EGL_WINDOW_BIT \
  --copt=-DMESA_EGL_NO_X11_HEADERS \
  --copt=-DEGL_NO_X11 \
  --define=OPENCV=source \
  mediapipe/modules/face_detection/face_detection_short_range_cpu.binarypb
```

结果：目标构建成功，两种 `PyRuntimeInfo` 路径相关的 `NoneType` 错误均消失。

日志：

`GPU构建产物备份_20260811/build_attempt4_patched_binary_graph_platform_runtime.log`

## 9. 最终 wheel 验收

| 检查项 | 结果 |
| --- | --- |
| 文件标签 | `cp38-cp38-linux_aarch64` |
| 包元数据版本 | `0.10.9+g1gpu` |
| 核心扩展格式 | ELF64、AArch64、动态链接共享库 |
| GPU 相关符号 | 包含 `TfLiteGpuDelegate`、`GlCalculatorHelper`、`InferenceCalculatorGl`、`glDispatchCompute` |
| GPU 动态依赖 | `libEGL.so.1`、`libGLESv2.so.2` |
| RUNPATH | `$ORIGIN/:$ORIGIN/..` |
| 构建根目录动态依赖 | 无 |
| Carotene 未解析符号 | `0` |
| `ldd` | 所有依赖均可在机器人系统解析 |

二进制中仍可能看到 OpenCV 编译期源码路径字符串，但它们不在 `DT_NEEDED`、RPATH 或 RUNPATH 中，不构成运行时依赖。

电脑端已经重新计算 wheel 的 SHA-256，结果与机器人端记录一致。

## 10. 隔离安装与导入验证

最终 GPU wheel 使用 `pip --target` 安装到：

`/home/unitree/mediapipe_gpu_runtime`

没有设置 `PYTHONPATH` 时：

| 项目 | 结果 |
| --- | --- |
| MediaPipe 版本 | `0.10.9` |
| 实际路径 | `/home/unitree/.local/lib/python3.8/site-packages/mediapipe` |

设置进程级 `PYTHONPATH=/home/unitree/mediapipe_gpu_runtime` 时：

| 项目 | 结果 |
| --- | --- |
| MediaPipe 版本 | `0.10.9+g1gpu` |
| 实际路径 | `/home/unitree/mediapipe_gpu_runtime/mediapipe` |

检查命令：

```bash
/usr/bin/python3 /path/to/validate_mediapipe_import_isolation.py

PYTHONPATH=/home/unitree/mediapipe_gpu_runtime \
  /usr/bin/python3 /path/to/validate_mediapipe_import_isolation.py
```

回退不需要卸载任何包，只要不为正式进程设置上述 `PYTHONPATH`，它就会继续使用原 CPU 版。

不要对系统环境执行 `pip uninstall mediapipe`，也不要把隔离目录写入全局 shell 配置。

## 11. GPU 冒烟测试

测试条件：

- 使用 `640×480` 空白帧。
- `num_hands=1`。
- 10 帧预热，60 帧计时。
- 不打开相机，不触发机器人动作。

结果：

| 指标 | 结果 |
| --- | ---: |
| 初始化 | EGL 1.5、OpenGL ES 3.2 成功 |
| Renderer | `NVIDIA Tegra Orin (nvgpu)/integrated` |
| GPU delegate | 创建成功 |
| 吞吐 | `129.03 FPS` |
| 平均延迟 | `7.19 ms` |
| P95 | `7.58 ms` |
| GR3D 峰值 | `77%` |

空白帧检测到手的数量为 0，这是预期结果。本测试同时满足“delegate 初始化成功”和“GPU 确实产生负载”两项条件。

## 12. CPU/GPU 公平对比

共同测试条件：

- 视频：`wave_1.mp4`。
- 视频实际规格：`1280×720`、约 `59.18 FPS`、416 帧。
- 模型：`hand_landmarker.task`。
- `num_hands=1`。
- 同一个最终 GPU wheel，仅切换 CPU/GPU delegate。
- 20 帧预热，300 帧计时。
- 不按视频播放时钟限帧，测量最大处理吞吐。

| 指标 | CPU delegate | GPU delegate | 对比 |
| --- | ---: | ---: | ---: |
| 吞吐 FPS | 31.09 | 103.94 | GPU 为 `3.343×` |
| 平均延迟 | 30.88 ms | 8.20 ms | GPU 降低 `73.45%` |
| P95 延迟 | 31.92 ms | 8.89 ms | GPU 更低 |
| P99 延迟 | 34.06 ms | 9.44 ms | GPU 更低 |
| 最大延迟 | 37.03 ms | 9.92 ms | GPU 更低 |
| 进程 CPU 占一个核心百分比 | 126.35% | 188.07% | 见下方说明 |
| CPU 工作量/帧 | 40.64 ms | 18.10 ms | GPU 降低 `55.47%` |
| 检测到手 | 300/300 | 300/300 | 一致 |

GPU 测试的进程 CPU 百分比更高，是因为不限帧状态下单位时间处理了约 3.34 倍的帧数，不表示单帧 CPU 成本更高。按单帧 CPU 工作量计算，GPU 路径降低约 55.47%。

同期 `tegrastats` 结果：

- CPU delegate：GR3D 峰值 `2%`，属于背景负载。
- GPU delegate：GR3D 峰值 `55%`，59 个采样中 30 个非零，平均 `25.81%`。

原始结果文件：

- `GPU构建产物备份_20260811/cpu_wave_300.json`
- `GPU构建产物备份_20260811/gpu_wave_300.json`
- `GPU构建产物备份_20260811/cpu_gpu_wave_comparison_tegrastats.log`

## 13. 1000 帧稳定性测试

测试继续使用同一视频、模型、`num_hands=1` 和 GPU delegate。测试脚本在视频结束后从头循环读取，因此可以超过原视频的 416 帧。

| 指标 | 结果 |
| --- | ---: |
| 状态 | 成功 |
| 吞吐 | `103.94 FPS` |
| 平均延迟 | `8.12 ms` |
| P95 | `8.79 ms` |
| P99 | `9.48 ms` |
| 最大延迟 | `15.92 ms` |
| 检测到手 | 998/1000 帧 |
| GR3D 峰值 | `55%` |
| GR3D 平均值 | `38.61%` |
| GPU 非零采样 | 97/124 |

1000 帧吞吐与 300 帧 GPU 结果基本一致。测试期间没有发生崩溃、delegate 失效或延迟持续恶化。

原始结果文件：

- `GPU构建产物备份_20260811/gpu_wave_1000_stability.json`
- `GPU构建产物备份_20260811/gpu_wave_1000_stability_tegrastats.log`

## 14. 构建脚本说明

电脑端 `gpu_build_tools` 中的关键文件：

| 文件 | 用途 |
| --- | --- |
| `bazel` | 固定构建根目录、缓存、并行度和内存上限的 Bazel 包装器 |
| `prepare_mediapipe_gpu_build.sh` | 准备源码、工具链、虚拟环境和固定 Python 包版本 |
| `apply_mediapipe_gpu_build_patches.sh` | 幂等应用两个源码补丁并验证关键内容 |
| `validate_patched_binary_graph.sh` | 单独验证原失败 binary graph 目标 |
| `build_mediapipe_gpu_wheel.sh` | 检查固定版本并执行完整 GPU wheel 构建 |
| `validate_mediapipe_import_isolation.py` | 输出实际导入的 MediaPipe 版本与路径 |
| `benchmark_mediapipe_delegate.py` | 使用空白帧或视频测试 CPU/GPU delegate |
| `inspect_video_metadata.py` | 检查测试视频分辨率、帧率和帧数 |

脚本中的构建根目录固定为：

`/home/unitree/mediapipe_gpu_build_0_10_9`

恢复或重建时应继续复用现有的 `bazel_cache` 和 `repository_cache`，避免重新下载、分析和编译所有外部依赖。

建议执行顺序：

```bash
# 这些脚本应先从电脑端 gpu_build_tools 同步到机器人上的可执行工作目录。
bash apply_mediapipe_gpu_build_patches.sh
bash validate_patched_binary_graph.sh
bash build_mediapipe_gpu_wheel.sh
```

每一步完成后先检查状态文件和日志，不要在定点目标仍失败时直接开始完整 wheel 构建。

## 15. 日志与归档

电脑备份目录内的重要文件：

| 文件 | 内容 |
| --- | --- |
| `build_attempt4_patched_binary_graph_platform_runtime.log` | 补丁后的定点 binary graph 验证 |
| `build_attempt5_full_gpu_wheel.log` | 完整构建及 `packaging` 问题 |
| `build_attempt6_packaging_fixed_gpu_wheel.log` | 初版 wheel，存在 Carotene 导入问题 |
| `build_attempt7_opencv_carotene_fixed_gpu_wheel.log` | 最终成功构建日志 |
| `environment_before_build.txt` | 构建前系统、Python、磁盘和内存信息 |
| `mediapipe_commit.txt` | MediaPipe 源码提交 |
| `bazel_version.txt` | Bazel 版本 |
| `gpu_blank_smoke.json` | GPU 空白帧冒烟结果 |
| `cpu_wave_300.json` | CPU 300 帧基准结果 |
| `gpu_wave_300.json` | GPU 300 帧基准结果 |
| `gpu_wave_1000_stability.json` | GPU 1000 帧稳定性结果 |
| `*.log` | 测试运行日志和 `tegrastats` 原始采样 |

只应分发或部署第 7 次构建生成、且 SHA-256 与本文一致的 wheel。

## 16. 当前机器人状态

验收完成时：

- 原 CPU MediaPipe 0.10.9 仍可正常导入。
- GPU MediaPipe 0.10.9+g1gpu 只在显式设置进程级 `PYTHONPATH` 时导入。
- 正式主程序仍在运行，验收时进程号为 1431；进程号会在机器人重启后变化，不能作为永久标识。
- 没有残留需要依赖的临时 Bazel 缓存修改；关键修复都已落入补丁文件。
- 最终 wheel、哈希、日志和测试结果已经在电脑端备份。

## 17. 后续接入建议

GPU 版已经满足以下接入门槛：

- 可以在目标 ARM64 机器人上正常导入。
- EGL/GLES 和 GPU delegate 可以初始化。
- `tegrastats` 证明实际使用 NVIDIA GPU。
- 相同输入下吞吐约为 CPU 的 3.343 倍。
- 平均延迟和 P95 明显降低。
- 1000 帧测试稳定。

下一步应作为独立变更处理正式 HandRecognition 接入：

1. 只给 HandRecognition 进程设置 `PYTHONPATH=/home/unitree/mediapipe_gpu_runtime`，不要全局设置。
2. 增加显式 GPU delegate 配置，并保留 CPU delegate 回退路径。
3. 启动时记录 MediaPipe 版本、实际模块路径、delegate 类型、EGL 和 GPU 初始化结果。
4. 先使用现有视频做正式代码路径的无动作验证。
5. 再做相机输入验证；相机验证仍不得调用机器人动作。
6. 做更长时间的温度、功耗、内存和延迟稳定性测试。
7. GPU 初始化或推理异常时自动切回 CPU，不应导致主程序退出。
8. 验收通过后再单独评估是否纳入开机启动配置。

生产接入前不要删除以下内容：

- `/home/unitree/mediapipe_gpu_build_0_10_9`
- `/home/unitree/mediapipe_gpu_runtime`
- 电脑端 `gpu_build_tools`
- 电脑端 `GPU构建产物备份_20260811`

## 18. 回退方案

当前隔离方式本身就是回退机制：

1. 停止给目标进程设置 `PYTHONPATH=/home/unitree/mediapipe_gpu_runtime`。
2. 重新启动目标进程。
3. 使用 `validate_mediapipe_import_isolation.py` 核对实际加载路径。
4. 确认版本恢复为原 CPU 版 `0.10.9`，路径位于 `/home/unitree/.local/lib/python3.8/site-packages/mediapipe`。

不需要卸载 GPU wheel，也不需要修改系统 Python。若未来要清理隔离目录，应先确认正式程序和启动脚本均未引用该目录，并单独执行有备份的清理操作。

## 19. 交接结论

MediaPipe 0.10.9 ARM64 GPU wheel 的编译问题已经解决，最终产物经过架构、ABI、动态链接、导入隔离、GPU 实际负载、CPU/GPU 对比和 1000 帧稳定性验证。现阶段不存在继续构建 wheel 的必要，后续工作重点应从“解决编译”切换为“将已验证的隔离 GPU 运行时安全接入正式 HandRecognition”。
