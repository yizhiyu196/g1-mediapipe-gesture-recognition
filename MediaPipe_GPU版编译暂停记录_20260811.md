# MediaPipe GPU 版编译暂停记录

## 1. 当前结论

截至 2026 年 8 月 11 日 16:34，暂停项已经恢复并处理完成：MediaPipe 0.10.9 ARM64 GPU wheel 已成功编译、校验、备份、隔离安装并完成无动作验证。

- 最终构建状态文件为 `0`。
- wheel：`mediapipe-0.10.9+g1gpu-cp38-cp38-linux_aarch64.whl`
- 大小：`33,293,445` 字节。
- SHA-256：`46f43944d9f191e8e7e502349add19aecd973fb3f98b95bbcb6b2fc222be6f01`
- 独立 GPU 运行目录：`/home/unitree/mediapipe_gpu_runtime`
- 不设置 `PYTHONPATH` 时仍导入原 CPU 版 `0.10.9`。
- 设置独立 `PYTHONPATH` 后导入 GPU 版 `0.10.9+g1gpu`。
- GPU delegate 已成功初始化 NVIDIA Tegra Orin，并由 `tegrastats` 确认实际 GPU 负载上升。
- 300 帧公平对比中，GPU 吞吐为 CPU 的约 `3.34` 倍，平均推理延迟降低约 `73.45%`。
- 1000 帧 GPU 稳定性测试通过，吞吐与 300 帧测试基本一致。
- 原 CPU MediaPipe、正式主程序、相机和动作逻辑均未被替换或接入新环境。

本文第 2 至第 8 节保留暂停时的历史现场；最终恢复过程和结果见第 9 节。

## 2. 暂停时的机器人状态

连接方式：WiFi SSH，地址为 `192.168.10.98`，用户为 `unitree`。

机器人在构建失败之后发生过一次重启。该重启不是本次操作主动执行的。核对时机器人已启动约 4 分钟：

- 原正式主程序已经自动恢复运行：
  `/usr/bin/python3 /home/unitree/run/g1/main_robot.py eth0 0`
- 当前正式主程序 PID：`1431`
- 重启前记录的正式主程序 PID：`1428`
- 重启时间约为：`2026-08-11 13:48:26`

重启后再次核对的原 CPU 环境：

| 软件 | 版本 | 安装位置 |
| --- | --- | --- |
| MediaPipe | 0.10.9 | `/home/unitree/.local/lib/python3.8/site-packages` |
| NumPy | 1.24.4 | `/home/unitree/.local/lib/python3.8/site-packages` |
| Protobuf | 3.20.3 | `/home/unitree/.local/lib/python3.8/site-packages` |

此前核对过的硬件和基础环境：

- 架构：`aarch64`
- 系统 Python：3.8.10
- 内存：约 15 GiB
- 交换分区：约 7.5 GiB
- 磁盘可用空间：约 1.7 TiB
- 构建期间可用内存约 11 GiB，交换分区未被使用

## 3. 已经完成的工作

### 3.1 建立了完全隔离的构建目录

机器人构建根目录：

`/home/unitree/mediapipe_gpu_build_0_10_9`

所有源码、Bazel、Protoc、虚拟环境、缓存、日志和测试数据均放在该目录中。没有把编译依赖安装进系统 Python，也没有改动正式项目目录。

主要子目录：

- `source`：MediaPipe 0.10.9 源码
- `venv`：隔离的 Python 构建环境
- `bin`：隔离的 Bazel 启动文件
- `protoc`：隔离的 Protoc 3.19.1
- `bazel_cache`：Bazel 输出和外部仓库目录
- `repository_cache`：Bazel 下载缓存
- `logs`：构建日志
- `artifacts`：预定的 wheel 输出目录，目前为空
- `test_data`：无动作测试脚本、模型和测试视频

### 3.2 准备并校验了固定版本的构建工具

已经准备：

- MediaPipe 源码版本：`v0.10.9`
- MediaPipe 提交：`4237b765ce95af0813de4094ed1e21a67bad2a5f`
- Bazel：6.1.1，符合该版本 MediaPipe 的 `.bazelversion`
- Protoc：3.19.1
- 构建虚拟环境中的 pip：24.3.1
- setuptools：75.3.2
- wheel：0.45.1

重要文件校验值：

- `bazel-6.1.1-linux-arm64`
  `aaf6a5f13cdaffd56b6821c9956b3e0749b76b14a0d87c303c3d72e1a58dbfd2`
- MediaPipe LF 源码归档
  `dc1739d1df37896ee579fe0e30a46c5f6f5b46ec995594393023488d4f08f2bb`
- `protoc-3.19.1-linux-aarch_64.zip`
  `086e40c1658d241b2aefae659778637055b7c02e166fe2c835929a3066d41be3`

### 3.3 解决了源码下载和换行问题

直接在机器人上执行完整 Git 克隆时，WiFi/GnuTLS 连接不稳定。随后在电脑上使用官方 Git 仓库的浅克隆和稀疏检出取得所需源码，并验证提交号。

Windows 自动转换 CRLF 曾导致 `.bazelversion` 的严格内容校验失败。已经关闭该源码副本的 `core.autocrlf`，重新检出 LF 文件并重新生成归档。机器人端与电脑端归档的 SHA-256 一致。

### 3.4 已确认实际启用了 GPU 编译参数

构建进程中已核对到以下参数：

- `MEDIAPIPE_DISABLE_GPU=0`
- `-DTFLITE_GPU_EXTRA_GLES_DEPS`
- `-DMEDIAPIPE_OMIT_EGL_WINDOW_BIT`
- `-DMESA_EGL_NO_X11_HEADERS`
- `-DEGL_NO_X11`

因此当前尝试不是普通 CPU wheel 构建，而是按 MediaPipe 0.10.9 官方 `setup.py` 的 Linux GPU 分支进行构建。

### 3.5 已完成大量首次构建依赖下载

首次构建已经下载或展开了大量 Bazel 外部依赖，包括：

- TensorFlow
- LLVM
- TF Runtime
- XNNPACK
- OpenCV 3.4.10
- libedgetpu
- rules_foreign_cc
- rules_nodejs 等

这些内容仍保存在隔离 Bazel 缓存中。恢复构建时可以继续复用，不需要重新下载全部内容。

### 3.6 已准备“只识别、不执行动作”的测试工具

本地新增脚本：

`C:/Users/31132/Desktop/G1/mediapipe/gpu_build_tools/benchmark_mediapipe_delegate.py`

脚本特性：

- 不导入机器人动作模块
- 不调用摄像头
- 只读取现有视频或合成空白帧
- 可明确选择 `cpu` 或 `gpu` delegate
- 默认 `num_hands=1`
- 记录初始化时间、吞吐 FPS、平均延迟、P50、P95、P99、进程 CPU 时间和识别帧数
- 输出 JSON，便于 CPU/GPU 严格对比

已复制到机器人隔离测试目录：

- `benchmark_mediapipe_delegate.py`
- `wave_1.mp4`
- `hand_landmarker.task`

校验值：

- `wave_1.mp4`
  `a4d273724af1d2a140c20c86c160dec4902e71871a3981521121bd7a627f81b0`
- `hand_landmarker.task`
  `fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1`

测试脚本目前只是准备完成，尚未执行，因为 GPU wheel 还没有生成。

## 4. 遇到的问题及处理结果

### 4.1 问题一：系统 Protoc 版本过旧

第一次构建失败原因：

- 机器人系统 `/usr/bin/protoc` 为 3.6.1
- MediaPipe 0.10.9 的 proto 文件使用了 proto3 optional
- Protoc 3.6.1 无法处理该语法

处理结果：已解决。

解决方式：

- 下载并校验官方 Protoc 3.19.1 ARM64 版本
- 解压到隔离目录
- 构建脚本显式设置：
  `PROTOC=/home/unitree/mediapipe_gpu_build_0_10_9/protoc/bin/protoc`
- 没有替换系统 `/usr/bin/protoc`

对应日志：

`/home/unitree/mediapipe_gpu_build_0_10_9/logs/build_attempt1_protoc_3_6_failure.log`

### 4.2 问题二：rules_foreign_cc 在 ARM64 上自举 Ninja 失败

第二次构建已经成功完成：

- 全部 Python proto 生成
- 四个 MediaPipe metadata schema Bazel 目标
- 多个 MediaPipe `.tflite` 模型资源目标
- OpenCV、XNNPACK 等外部依赖下载和分析

随后在生成第一个 binary graph 时失败。

首个实际错误：

```text
Error in depset: at index 0 of transitive,
got element of type NoneType, want depset
```

错误位置：

`rules_foreign_cc/foreign_cc/built_tools/ninja_build.bzl`

原因判断：

- MediaPipe 0.10.9 固定使用 `rules_foreign_cc 0.9.0`
- ARM64 平台没有匹配的预编译 Ninja 工具链，因此会走 Ninja 源码自举
- 该版本代码无条件把 `py_toolchain.py3_runtime.files` 放入 `depset(transitive=...)`
- 当前 Bazel/Python 工具链返回的 `files` 为 `None`
- `depset` 不接受 `NoneType`，因此在分析阶段直接失败，尚未进入 OpenCV 的真实 C++ 编译

处理结果：根因已定位，但补丁尚未应用。

拟采用的最小补丁：

- 保留 Python 解释器作为直接工具
- 当 `py3_runtime.files` 有值时才放入 `transitive`
- 当它为 `None` 时传入空列表
- 通过 MediaPipe `WORKSPACE` 的 `http_archive(patches=...)` 应用，使修改可复现，而不是只改一次 Bazel 临时缓存

对应日志：

`/home/unitree/mediapipe_gpu_build_0_10_9/logs/build_attempt2_binary_graph_failure.log`

## 5. 已解决和未解决事项汇总

### 已解决

- WiFi SSH 可以连接机器人
- 已确认 ARM64、Python、内存、磁盘和 CPU MediaPipe 基线
- 已建立不影响正式环境的隔离构建目录
- 已取得并验证正确的 MediaPipe 0.10.9 官方源码提交
- 已解决 Windows CRLF 导致的版本校验问题
- 已准备并校验 Bazel 6.1.1 ARM64
- 已解决系统 Protoc 3.6.1 过旧问题
- 已确认 GPU 编译参数确实传入 Bazel
- 已完成大部分首次外部依赖下载并保留缓存
- 已保存两次失败的完整日志
- 已准备 `num_hands=1` 的 CPU/GPU 无动作测试脚本、模型和视频
- 已确认机器人重启后原 CPU MediaPipe 环境仍保持原版本
- 已确认机器人重启后正式主程序已经自动恢复运行

### 尚未解决或尚未执行

- `rules_foreign_cc 0.9.0` 的 ARM64 Ninja 自举兼容补丁尚未应用
- GPU wheel 尚未编译成功
- GPU wheel 尚未复制回电脑做本地备份
- 独立 GPU 运行目录尚未创建
- GPU delegate 尚未完成空白帧冒烟测试
- GPU delegate 尚未完成已验收视频测试
- `num_hands=1` 的 CPU/GPU 性能对比尚未执行
- 尚未核对 GPU delegate 是否实际调用 G1 的 NVIDIA GPU
- 尚未给出 GPU 相对 CPU 的最终收益结论
- 尚未把 GPU 环境接入正式 HandRecognition
- 尚未进行任何 GPU 生产部署或开机启动配置

## 6. 本地已经生成的文件

目录：

`C:/Users/31132/Desktop/G1/mediapipe/gpu_build_tools`

主要文件：

- `bazel`：隔离 Bazel 包装器，固定构建根目录、缓存、并行度和内存上限
- `prepare_mediapipe_gpu_build.sh`：准备源码、虚拟环境和工具
- `build_mediapipe_gpu_wheel.sh`：执行 GPU wheel 构建并记录状态
- `benchmark_mediapipe_delegate.py`：无相机、无动作 CPU/GPU 基准脚本
- `downloads/bazel-6.1.1-linux-arm64`
- `downloads/protoc-3.19.1-linux-aarch_64.zip`
- `downloads/mediapipe-v0.10.9-g1-build-source-lf.tar.gz`

另外还存在早期失败或不完整的下载副本，尚未清理，以免在恢复构建前误删仍有诊断价值的文件。

## 7. 恢复工作时的建议顺序

1. 再次确认正式主程序和 CPU MediaPipe 环境正常。
2. 为 `rules_foreign_cc 0.9.0` 新建最小 `.diff` 补丁。
3. 在隔离源码的 `WORKSPACE` 中通过 `http_archive` 应用补丁。
4. 先单独重跑失败的 binary graph Bazel 目标，验证补丁有效。
5. 验证通过后重跑 `build_mediapipe_gpu_wheel.sh`，复用现有缓存。
6. wheel 成功后，先复制回电脑保存并核对 SHA-256。
7. 使用 `pip --target` 安装到 `/home/unitree/mediapipe_gpu_runtime`，不覆盖 CPU 版。
8. 不设置 `PYTHONPATH` 时验证仍导入原 CPU 版。
9. 设置独立 `PYTHONPATH` 后运行 GPU 空白帧冒烟测试。
10. 运行同一 `wave_1.mp4`、同一模型、同一 `num_hands=1` 的 CPU/GPU 对比测试。
11. 同时采集 `tegrastats`，确认 GPU 负载确实上升。
12. 根据 FPS、P95 延迟、CPU 占用和稳定性决定是否值得接入正式程序。

在第 12 步得出结论前，不建议修改正式 HandRecognition 的运行环境或启动配置。

## 8. 安全边界

本次工作始终遵守以下边界：

- 没有触发任何机器人动作
- 没有接管或打开相机
- 没有停止正式服务
- 没有覆盖原 CPU MediaPipe
- 没有使用系统级 pip 安装 GPU wheel
- 没有修改历史 `asr copy`
- 没有把未验证的 GPU 环境接入正式启动链

因此当前可以安全保持暂停状态。恢复时应继续使用隔离目录和无动作视频测试流程。

## 9. 恢复执行与最终结果

### 9.1 `rules_foreign_cc` 补丁已经可复现应用

已创建并应用：

- `rules_foreign_cc_0_9_0_py_runtime_files.diff`
- `mediapipe_0_10_9_rules_foreign_cc_workspace.diff`

MediaPipe `WORKSPACE` 通过 `http_archive(patches=...)` 应用依赖补丁，没有直接修改 Bazel 缓存中的临时源码。最终补丁同时兼容两种 Bazel `PyRuntimeInfo`：

- 有 `interpreter` 文件时使用 `interpreter` 和 `files`。
- 平台运行时没有 `interpreter` 文件时使用 `interpreter_path`，并避免把 `None` 传给 `depset`。

原失败目标 `mediapipe/modules/face_detection/face_detection_short_range_cpu.binarypb` 在第 4 次尝试中单独构建成功，原来的两类 `NoneType` 错误均消失。

对应日志：

`build_attempt4_patched_binary_graph_platform_runtime.log`

### 9.2 完整 wheel 构建中解决的后续问题

完整构建随后成功进入 OpenCV CMake/Ninja 实际编译阶段，并遇到两个新的独立问题。

第一项是 Python 打包依赖不兼容：

- `setuptools 75.3.2`
- 系统透入虚拟环境的 `packaging 20.3`
- 错误：`canonicalize_version() got an unexpected keyword argument 'strip_trailing_zero'`

处理方式是在隔离构建虚拟环境中固定 `packaging==24.2`，并同步写入准备和构建脚本。系统 Python 中的 `packaging 20.3` 没有被卸载或覆盖。

第二项是 ARM64 OpenCV Carotene 静态链接缺失：

- 初版 wheel 导入时报 `carotene_o4t::rgb2hsv` 未定义符号。
- OpenCV 已生成 `libtegra_hal.a`，但 MediaPipe 静态链接参数没有包含它。
- 已创建 `mediapipe_0_10_9_opencv_carotene_aarch64.diff`。
- 补丁仅在 Bazel `cpu=aarch64` 时声明 `libtegra_hal.a`，并把 OpenCV 3rdparty 库安装到 `rules_foreign_cc` 的标准 `lib/` 输出目录。
- 最终链接参数包含 `libtegra_hal.a`，wheel 中未解析的 `carotene_o4t` 符号数量为 `0`。

最终完整日志：

`build_attempt7_opencv_carotene_fixed_gpu_wheel.log`

### 9.3 wheel 验收结果

最终产物检查结果：

| 项目 | 结果 |
| --- | --- |
| MediaPipe 版本 | `0.10.9+g1gpu`，基础版本为 0.10.9 |
| Python ABI | `cp38-cp38` |
| 平台标签 | `linux_aarch64` |
| 核心扩展 | ELF64、AArch64、动态链接共享库 |
| GPU 代码 | 包含 `TfLiteGpuDelegate`、`GlCalculatorHelper`、`InferenceCalculatorGl`、`glDispatchCompute` 等符号 |
| GPU 动态依赖 | `libEGL.so.1`、`libGLESv2.so.2` |
| RUNPATH | `$ORIGIN/:$ORIGIN/..` |
| 构建目录动态依赖 | 无 |
| `ldd` | 所有依赖均能在机器人系统中解析 |

二进制中仍存在 OpenCV 编译期源码路径字符串，但不在 `DT_NEEDED`、RPATH 或 RUNPATH 中，不会让运行时依赖构建目录。

### 9.4 电脑备份

最终 wheel、SHA-256、环境记录、构建日志和测试结果已保存到：

`C:/Users/31132/Desktop/G1/mediapipe/GPU构建产物备份_20260811`

电脑端重新计算的 SHA-256 与机器人记录完全一致。

### 9.5 导入隔离验证

| 环境 | 实际导入结果 |
| --- | --- |
| 不设置 `PYTHONPATH` | `/home/unitree/.local/lib/python3.8/site-packages/mediapipe`，版本 `0.10.9` |
| `PYTHONPATH=/home/unitree/mediapipe_gpu_runtime` | `/home/unitree/mediapipe_gpu_runtime/mediapipe`，版本 `0.10.9+g1gpu` |

原 CPU 版没有卸载或覆盖。SSH 无图形显示时出现的 GDK 提示不影响 MediaPipe 导入或 GPU delegate。

### 9.6 GPU 空白帧冒烟测试

测试设置：

- 空白帧，`640×480`
- `num_hands=1`
- 10 帧预热，60 帧计时
- 不启用相机，不调用机器人动作

关键日志：

- EGL 1.5 初始化成功。
- OpenGL ES 3.2 初始化成功。
- Renderer：`NVIDIA Tegra Orin (nvgpu)/integrated`。
- TensorFlow Lite GPU delegate 创建成功。
- `tegrastats` 的 GR3D 峰值达到 `77%`。

冒烟性能：`129.03 FPS`，平均延迟 `7.19 ms`，P95 `7.58 ms`。

### 9.7 CPU/GPU 公平对比

共同条件：

- `wave_1.mp4`：`1280×720`、约 `59.18 FPS`、416 帧
- `hand_landmarker.task`
- `num_hands=1`
- 同一 GPU wheel 中分别选择 CPU/GPU delegate
- 20 帧预热，300 帧计时
- 不限帧，比较最大吞吐

| 指标 | CPU delegate | GPU delegate | 结果 |
| --- | ---: | ---: | ---: |
| 吞吐 FPS | 31.09 | 103.94 | GPU 为 `3.343×` |
| 平均延迟 | 30.88 ms | 8.20 ms | GPU 降低 `73.45%` |
| P95 延迟 | 31.92 ms | 8.89 ms | GPU 明显更低 |
| P99 延迟 | 34.06 ms | 9.44 ms | GPU 明显更低 |
| 最大延迟 | 37.03 ms | 9.92 ms | GPU 明显更低 |
| 进程 CPU 占一个核心百分比 | 126.35% | 188.07% | GPU 因不限帧并处理 3.34 倍帧数而更高 |
| CPU 工作量/帧 | 40.64 ms | 18.10 ms | GPU 降低 `55.47%` |
| 检测到手的帧数 | 300/300 | 300/300 | 一致 |

公平对比时间段的 `tegrastats`：

- CPU delegate：GR3D 峰值 `2%`，属于背景噪声。
- GPU delegate：GR3D 峰值 `55%`，59 个采样中 30 个非零，平均 `25.81%`。

### 9.8 GPU 1000 帧稳定性测试

结果：

- 状态：成功
- 吞吐：`103.94 FPS`
- 平均延迟：`8.12 ms`
- P95：`8.79 ms`
- P99：`9.48 ms`
- 最大延迟：`15.92 ms`
- 检测到手：998/1000 帧
- GR3D 峰值：`55%`
- 124 个采样中 97 个 GPU 负载非零，平均 `38.61%`

吞吐与 300 帧 GPU 测试几乎完全一致，未发生崩溃、delegate 失效或延迟持续恶化。

### 9.9 最终接入建议

GPU 版已经满足“确实调用 NVIDIA GPU、运行稳定、收益明显”的接入门槛。建议下一步对正式 HandRecognition 做可回退的分阶段接入，保留原 CPU 路径作为回退选项。

本次没有修改正式 HandRecognition、启动配置、相机服务或动作逻辑，也没有触发机器人动作。正式接入应作为单独变更执行并再次做无动作验收。
