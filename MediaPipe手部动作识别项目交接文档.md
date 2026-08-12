# MediaPipe 手部动作识别项目交接文档

交接日期：2026-08-10  
项目目录：`<工作区目录>\mediapipe`
公司二开基线：`<工作区目录>\robot_g1_backup_20260805`

## 1. 文档用途

本文用于让新的开发者或新的 Codex 上下文快速接手项目。内容以本地现有代码、阶段验收记录和实机测试结果为准，集中说明：

- 项目最终要做什么。
- 当前已经完成什么。
- 下一步按什么顺序继续。
- 哪些结论已经实测，不要重复试错。
- 哪些只是当前固定展厅场景下的适用边界。

详细算法阈值以 `config.yaml` 为唯一准源；本文只记录架构、验收结论和关键踩坑。各阶段的推导和数据见文末“本地文档索引”。

## 2. 一句话状态

当前已经完成“G1 头部相机画面 → MediaPipe 手部关键点 → 比心/挥手/握手规则 → 连续确认与防重复 → G1 固件预置动作”的单主程序闭环，三个动作已由用户现场确认可用。正式部署目标已经明确：公司二开项目 `robot_g1_backup_20260805` 是集成主体，MediaPipe 用来替换其中旧的手势识别功能，不是另起一套互不关联的机器人主程序。剩余首要工作是先统一 G1 相机输入层，再把 MediaPipe 识别核心按旧模块接口接入公司主程序。

## 3. 项目目标和范围

### 3.1 最终目标

机器人位于固定展厅位置，通过 G1 头部 RealSense 观察访客手势，识别以下三个动作并触发固件预置动作：

| 视觉事件 | 中文含义 | G1 动作 ID | 固件动作名称 |
| --- | --- | ---: | --- |
| `wave` | 挥手 | 25 | `wave_under_head` |
| `handshake` | 握手手型 | 27 | `shake_hand` |
| `heart` | 单手比心 | 20 | `make_heart_with_both_hands` |
| 内部复位 | 释放手臂 | 99 | `release_arm` |

视觉侧识别的是单手手势，`heart` 事件触发的是机器人固件已有的双手比心动作。

### 3.2 识别技术路线

- 使用 MediaPipe Hand Landmarker 的 21 个手部关键点。
- 不依赖人体 Pose、肩宽、Face、Holistic 或完整身体画面。
- 图像坐标用于画面位置、轨迹和主手跟踪。
- 世界坐标用于关节夹角、相对深度和尺度归一化。
- 单帧规则只输出候选；只有事件状态机产生的 `GestureEvent` 才能触发机器人。
- 原 YOLO 动作识别方案已经被本项目的 MediaPipe 方案替代，后续不迁移、不维护，也不纳入当前任务范围。

### 3.3 当前部署边界

用户已经确认机器人机位、相机视角和访客交互区域在展厅中相对固定，当前识别速度和准确率满足使用要求，因此跳过扩充人员、左右手、距离、光照和长时间困难负样本的实机测试。

这不是通用场景泛化结论。如果以后移动机器人、改变相机角度、明显改变灯光或扩大交互区域，必须重新执行阶段 6 和阶段 7 的验证。

### 3.4 公司二开项目中的替换定位

`robot_g1_backup_20260805` 是从机器人 `/home/unitree/run/g1` 复制到本地的公司二次开发内容。正式部署不是把当前 `mediapipe` 目录作为另一套机器人业务独立运行，而是把已经验收的 MediaPipe 识别能力集成到这套公司项目中。

已经确认的开机启动和调用链如下：

```text
/etc/systemd/system/unitree-robot.service
   ↓ /usr/bin/python3 /home/unitree/run/g1/main_robot.py eth0 0
main_robot.py
   ↓ from asr.robot_act import RobotAct
asr/robot_act.py
   ↓ 按语音命令创建并启动 HandRecognition
asr/hand_recognition.py
```

当前旧 `asr/hand_recognition.py` 使用 `VideoClient.GetImageSample()` 每两秒取一帧，再调用远程视觉 API 返回 `handshake / wave / heart / none`。MediaPipe 的直接替换目标就是这段识别实现。

集成时应尽量保持旧模块对 `RobotAct` 暴露的兼容接口：

- `start()` 和 `stop()` 生命周期。
- `on_handshake`、`on_wave`、`on_heart` 三个事件回调。
- 只在事件状态机确认后调用一次回调，不把逐帧候选直接传给动作层。

公司现有 `RobotAct._handle_handshake()`、`_handle_wave()`、`_handle_heart()` 负责语音和动作响应，默认属于识别模块之外的业务逻辑。当前独立 MediaPipe 项目另有已实测的动作 ID 25、27、20；正式合并时必须明确只保留一套动作执行路径，不能让公司回调与 `G1ActionDispatcher` 同时响应同一个事件。若需求只是“替换识别”，默认保留公司回调，并把动作映射变更作为单独决策和验收项。

`asr copy` 不在当前 `unitree-robot.service` 启动链中，它是历史副本，不要把改动误做在该目录。

## 4. 已确定的统一相机架构

后续必须按以下结构演进：

```text
G1 RealSense
   ↓
teleimager（唯一相机服务、唯一设备所有者）
   ↓ ZMQ，允许多个订阅者
g1_teleimager_source.py（统一接收接口）
   ├─ MediaPipe 手势识别
   ├─ 独立预览或诊断消费者
   └─ 未来其他需要 G1 实时画面的程序
```

### 4.1 需要修改的范围

只修改其他需要读取 G1 实时画面的视觉程序：

- 公司二开项目中实际启用的 `asr/hand_recognition.py`。
- 公司二开项目中 `asr/robot_act.py` 的相机创建、依赖注入和 `capture_image()`；只在统一相机输入所需范围内做最小修改。
- 原来使用 `VideoClient.GetImageSample()` 的业务代码。
- 原来直接用 `pyrealsense2`、V4L2 或 OpenCV 打开 G1 RealSense 的业务代码。
- 未来新增且确实需要 G1 实时画面的视觉程序。

这些程序最终都应通过统一的 `g1_teleimager_source.py` 订阅 ZMQ 图像，不再各自管理相机设备。

### 4.2 不需要修改的范围

- `g1_robot_action.py` 和宇树动作 SDK 调用。
- `hand_features.py`、`hand_tracker.py`、`gesture_recognizer.py` 和 `gesture_state_machine.py`。
- 公司二开项目中的语音、运控、导航和动作回调等不读取相机的业务逻辑。
- G1 原厂 `/unitree/module/video_hub_pc4/videohub_pc4` 文件本身。
- 本地图片和视频离线验证链路。
- 已被替换的旧 YOLO 项目；保持原状，不为本阶段做相机迁移。

`video_hub_pc4` 可以在相机服务启动器运行期间通过官方 `mscli` 暂停，并在退出时恢复，但不要修改或替换它的原厂二进制和服务描述文件。

### 4.3 当前实现与目标架构的差距

当前 `G1TeleimagerCameraSource` 同时承担两件事：

1. 找不到 teleimager 时，通过 SSH 启动服务并临时管理 `video_hub_pc4`。
2. 通过 ZMQ 订阅、解码并返回最新帧。

这适合当前“一个主程序独占相机”的运行方式，但不适合多个视觉程序同时运行。当前第一个启动 teleimager 的消费者也是服务所有者；它退出时会停止 teleimager，其他订阅者会立刻断流。并发启动还可能造成配置备份、PID 文件和设备所有权竞争。

因此，不能只把当前类原样复制到每个视觉程序中。下一步必须先把“服务生命周期”和“帧订阅”拆开。

## 5. 下一阶段的首要任务：共享相机输入层

### 5.1 推荐拆分

新增一个独立的相机服务启动器，例如：

```text
g1_camera_service_launcher.py
```

它是唯一允许执行以下操作的进程：

- 检查并暂停 `video_hub_pc4`。
- 备份 teleimager YAML。
- 关闭未使用的 WebRTC，只保留 ZMQ。
- 启动一个 `teleimager-server --rs`。
- 维护 PID、日志、健康状态和独占锁。
- 收到退出信号时停止 teleimager、恢复 YAML，并恢复原先运行的 `video_hub_pc4`。

`g1_teleimager_source.py` 随后改成纯订阅接口：

- 请求 `60000` 配置端口。
- 订阅 `head_camera` 的 `55555` ZMQ JPEG。
- 使用 `CONFLATE=1` 和 `RCVHWM=1`，只保留最新帧。
- 解码为 OpenCV BGR。
- 返回严格递增的本地单调时间戳。
- 关闭消费者时只关闭自己的 ZMQ socket，不停止 teleimager。

如果仍需保留单程序便捷模式，可以新增显式选项由主程序调用启动器，但默认共享模式下消费者不能拥有服务生命周期。

当前 SSH 连接配置和 OpenSSH 辅助函数位于历史兼容文件 `g1_camera_source.py`。拆分时建议把这些通用能力移动到中性的 `g1_connection.py`，再让启动器、订阅源和动作模块按需复用；不要让新的 teleimager 接口长期依赖一个以旧 `VideoClient` 命名的模块。

### 5.2 必须具备的并发保护

- 本地或远程独占锁，阻止两个相机启动器同时运行。
- 启动器 PID 与命令行双重校验，不能按模糊进程名误杀其他服务。
- 消费者退出不能影响其他消费者。
- 单个消费者卡顿时不能让 ZMQ 队列堆积旧帧。
- 启动器异常退出、SSH 断开、`Ctrl+C` 和正常退出都必须走恢复逻辑。
- 如果启动前 `video_hub_pc4` 没有运行，退出时不要擅自启动它。
- 不允许每个程序各自修改 `/home/unitree/teleimager/cam_config_server.yaml`。

### 5.3 迁移顺序

1. 先拆分并测试唯一启动器与纯订阅源。
2. 为机器人端增加本地运行模式：不再从机器人内部反向 SSH 自己，纯订阅源连接本机 teleimager ZMQ；服务生命周期仍由唯一启动器负责。
3. 迁移 `g1_camera_gesture_test.py`，验证 MediaPipe 行为不回归，并把 `--transport video-client` 从生产路径移除或明确标记为只读诊断兼容项。
4. 保留原始公司备份不动，在旁边建立集成工作副本；把 MediaPipe 核心、模型和配置加入该副本。
5. 用 MediaPipe 实现替换集成副本中实际启用的 `asr/hand_recognition.py`，保持 `start()/stop()` 和三个回调接口。
6. 将公司项目中仍需拍照的 `asr/robot_act.py` 视觉入口改为统一相机订阅，确保生产路径不再直接调用 `VideoClient` 或打开 RealSense；语音、导航和动作业务只做必要的依赖接线。
7. 增加一个轻量纯订阅冒烟脚本，用作第二消费者和取单帧测试，不引入另一套识别框架。
8. 验证一个启动器同时供公司主程序中的 MediaPipe 和轻量测试消费者订阅；任一消费者退出后，另一个仍应连续取帧。
9. 先在机器人上只打印识别事件，不执行动作；确认稳定后再启用唯一的一套动作回调。

当前已知需要关注的旧文件：

| 文件 | 当前情况 | 后续处理 |
| --- | --- | --- |
| `mediapipe/g1_camera_gesture_test.py` | 使用统一 teleimager 源，但当前源仍可能拥有服务 | 改为订阅共享服务 |
| `mediapipe/g1_camera_source.py` | 同时包含 SSH 公共能力和低帧率 `VideoClient` 桥接 | 移出通用 SSH 能力；旧取流仅保留诊断或弃用 |
| `robot_g1_backup_20260805/asr/hand_recognition.py` | 当前为低频取帧加远程视觉 API 分类 | 用 MediaPipe 规则和事件状态机替换，同时保持旧回调接口 |
| `robot_g1_backup_20260805/asr/robot_act.py` | 当前创建 `VideoClient`，手势与拍照入口共享它 | 只改相机依赖接线和仍在使用的视觉入口，保留其他业务逻辑 |
| `robot_g1_backup_20260805/asr copy/` | 不在开机启动链中 | 保持历史副本，不作为集成目标 |
| 待新增轻量订阅冒烟脚本 | 尚不存在 | 用于验证第二订阅者、单帧读取和退出隔离 |

旧 YOLO 目录和宇树 SDK 仓库中的官方示例都不属于当前业务改造范围，不需要批量改写。

### 5.4 共享相机阶段的完成标准

- G1 上任意时刻只有一个 teleimager 实例。
- MediaPipe 与独立轻量测试消费者能同时收到实时帧。
- 两个消费者都使用最新帧，不积压历史画面。
- 关闭任一消费者不会中断另一个消费者。
- 关闭启动器后 teleimager、临时端口和临时文件清理完成。
- 如果启动前 `video_hub_pc4` 正在运行，关闭启动器后它恢复运行。
- 全量单元测试继续通过，MediaPipe 实时预览保持至少 25 FPS，目标约 27～30 FPS。

## 6. 已完成工作

### 6.1 阶段 0～1：环境与单帧检测

- Windows 使用 `g1_vision` Conda 环境，Python 3.11.15。
- MediaPipe 1.0.0、OpenCV 5.0.0、NumPy 2.4.4 已验证。
- 官方 `hand_landmarker.task` 已保存到 `models/`。
- 单帧输出图像坐标、世界坐标、左右手分类和完整 21 点。
- 19 张真实标注图片在检测/存在阈值 `0.50/0.50` 下全部检出。
- MediaPipe 当前运行在电脑 CPU 上，日志显示 TensorFlow Lite XNNPACK delegate；没有启用 GPU delegate。

### 6.2 阶段 2：电脑摄像头实时链路

- 支持摄像头和视频文件统一输入。
- MediaPipe 使用 `VIDEO` 模式和严格递增时间戳。
- 电脑摄像头 `1280×720@30 FPS` 实测约 28.5 FPS。
- 支持预览、无窗口、截图、结果 JSON 和安全释放。

### 6.3 阶段 3：手部特征与主手跟踪

- 实现掌宽、掌长、尺度、掌心、包围框、关节角、手指状态、指尖距离和世界坐标归一化。
- 小手、贴边和世界几何退化帧会标记为低质量，不参与动作确认。
- 最多检测两只手，但只允许一只主手参与动作识别。
- 1287 帧用户视频中没有发生非预期主手切换。

### 6.4 阶段 4：三类规则识别

- `heart`：排除普通捏合、OK、握拳和三指伸展。
- `wave`：要求张掌并完成明显往返轨迹，不能用静态张掌直接触发。
- `handshake`：要求四指伸直且靠拢，优先排除比心和挥手。
- 规则输出候选分数、逐条证据和失败原因，便于定位阈值问题。
- 比心和握手统一图片验收均为 19/19。
- 普通张掌、捏合、进出画面和双手交叉视频没有新增比心或握手误报。

### 6.5 阶段 5：连续确认和防重复

事件流：

```text
IDLE → CANDIDATE → 单次 GestureEvent → COOLDOWN → WAIT_RELEASE → IDLE
```

- 比心：至少 350 ms、6 个样本。
- 挥手：轨迹规则完成后至少 100 ms、12 个候选样本。
- 握手：至少 600 ms、12 个样本。
- 候选窗口 700 ms，命中率至少 `2/3`。
- 触发后冷却 5 秒，连续可靠释放 0.5 秒后重新布防。
- 持续保持静态动作不会周期性重复触发。

### 6.6 阶段 6：图片和视频事件验收

- 8 段比心/握手保持和重复视频全部精确通过。
- 期望事件总数 12，实际事件总数 12，没有其他类型误事件。
- 6 段挥手正样本均且仅产生 1 次 `wave`。
- 6 段困难负样本均产生 0 次事件。
- `handshake_repeat_left.mp4` 补录后两次握手分别在约 0.60 秒和 14.95 秒确认。
- 当前磁盘上的视频名称是最终名称。曾经出现 `wave_6` 与 `diff_1` 标注互换，之后用户重新录制并覆盖；不要再次按旧记录交换文件。

### 6.7 阶段 7：G1 实时相机

- 稳定 SSH 地址使用 G1 Wi-Fi `192.168.10.98`。
- G1 内部宇树 SDK 的 DDS 网卡仍使用 `eth0`，不要把 SSH 地址与 SDK 网卡混淆。
- teleimager 配置为 `head_camera`、`1280×720@30 FPS`、ZMQ `55555`。
- 配置请求端口为 `60000`；WebRTC 端口原配置为 `60001`。
- 第一轮 G1 视角日志闭环处理 6077 帧，平均 28.9 FPS，三类事件均成功输出。
- 用户确认固定展厅视角下速度和准确率可接受，跳过额外场景扩充。

### 6.8 阶段 8：动作 SDK 和自动闭环

- 三个固件动作及 `release_arm` 已逐项实机验证，执行与释放返回码均为 0，并由用户现场确认。
- `G1RemoteActionClient` 实现动作 ID/名称双重白名单、SSH/SDK 超时和进程锁。
- `G1ActionDispatcher` 使用单工作线程；机器人动作期间丢弃新视觉事件，避免并发动作。
- 动作故障会锁存并使视觉闭环安全停止。
- 正常和异常退出都会尝试执行 `release_arm`。
- 自动视觉动作链路保持默认关闭，只有双重显式参数才启用。

### 6.9 相机卡顿修复

曾出现约 10～14 FPS 的明显卡顿。最终确认 MediaPipe 推理约 11～15 ms，不是主要瓶颈。问题来自：

- `video_hub_pc4` 与 teleimager 竞争 RealSense。
- teleimager 同时启用不需要的 WebRTC/H.264 编码。
- 预览叠加层曾对整张图像重复做透明混合。

当前单主程序方案会在会话内使用官方 `mscli` 暂停 `video_hub_pc4`，临时关闭 WebRTC，并在退出时恢复配置和官方相机服务；预览只混合局部区域。

实测结果：

| 场景 | 平均速度 | 平均 MediaPipe 推理 |
| --- | ---: | ---: |
| 独占相机、WebRTC 开启、无预览 | 13.7 FPS | 11.1 ms |
| 独占相机、WebRTC 关闭、无预览 | 28.1 FPS | 11.2 ms |
| WebRTC 关闭、优化叠加、本地预览 | 27.3 FPS | 11.1 ms |

最后一次核对时 teleimager 已退出，`55555/60000/60001` 没有临时监听，`video_hub_pc4` 已恢复运行。

## 7. 当前代码职责

| 文件 | 当前职责 |
| --- | --- |
| `config.yaml` | 全部识别、跟踪和状态机阈值的唯一配置源 |
| `hand_landmarker.py` | MediaPipe 模型加载、21 点标准化和绘制 |
| `hand_features.py` | 归一化几何特征、手指状态和质量门控 |
| `hand_tracker.py` | 主手选择、连续匹配和切换/丢失处理 |
| `gesture_recognizer.py` | `heart/wave/handshake/none` 候选与证据 |
| `gesture_state_machine.py` | 连续确认、防重复、冷却和释放 |
| `camera_source.py` | 电脑摄像头和视频文件输入 |
| `local_camera_gesture_test.py` | 本地摄像头/视频完整识别和终端日志 |
| `g1_camera_source.py` | SSH 连接公共能力及历史 `VideoClient` 兼容源 |
| `g1_teleimager_source.py` | 当前 teleimager 启停与 ZMQ 订阅耦合实现；下一步需要拆分 |
| `manage_g1_camera_service.py` | 通过官方 `mscli` 单独管理 `video_hub_pc4`，不操作运控服务 |
| `g1_camera_gesture_test.py` | G1 画面、MediaPipe、终端日志和可选动作闭环 |
| `g1_robot_action.py` | G1 预置动作白名单、安全检查和远程调用 |
| `g1_action_dispatcher.py` | 单工作线程动作调度、忙碌丢弃、故障锁存和退出复位 |
| `validate_*.py` | 图片、视频、规则和事件级离线验收 |
| `test_*.py` | 数学、规则、状态机、相机和动作单元测试 |

统一相机接口当前最重要的方法约定：

```python
with G1TeleimagerCameraSource(settings) as source:
    metadata = source.metadata()
    ok, frame_bgr, timestamp_ms = source.read()
```

下一阶段可以保留 `metadata()` 和 `read()` 形状，从而让上层 MediaPipe 及未来视觉算法不感知相机服务生命周期重构。

## 8. 环境、网络和运行事实

### 8.1 Windows 视觉环境

```text
Python:    python
项目目录: <工作区目录>\mediapipe
模型:     models\hand_landmarker.task
```

依赖安装：

```powershell
python -m pip install --no-user -r requirements.txt
```

不要改用工作区旧 `.venv` 作为当前正式环境。

### 8.2 G1 连接

- G1 稳定 Wi-Fi 地址：`192.168.10.98`。
- G1 PC2 内部地址：`192.168.123.164`。
- 电脑有线网卡曾误设为 `.164` 并造成地址冲突，后来改为 `192.168.123.99/24`。
- 当前跨电脑取流和 SSH 优先使用 Wi-Fi 地址。
- 机器人端动作 SDK 初始化使用 `eth0`。
- SSH 账号信息从工作区 `1.txt` 或环境变量读取；不要把密码写进源码、日志或交接文档。

### 8.3 G1 相机服务

- teleimager 目录：`/home/unitree/teleimager`。
- teleimager Conda 环境：`teleimager`。
- 相机配置：`/home/unitree/teleimager/cam_config_server.yaml`。
- RealSense 序列号：`344422070291`。
- 原厂相机服务由 `master_service.service` 管理。
- 正确的独立控制入口是 `/unitree/sbin/mscli ... video_hub_pc4`。
- 不要为了相机问题重启整个 `unitree-robot.service`，它还承载机器人主程序，范围过大。

### 8.4 公司二开项目和部署事实

- 本地公司二开基线目录：`<工作区目录>\robot_g1_backup_20260805`。
- `COPY_MANIFEST.txt` 记录其来源为机器人 `/home/unitree/run/g1`，共复制 133 个文件，并跳过 32 个运行期目录或文件，例如日志、缓存、图片和临时音频。
- 因此该目录是代码集成基线，不是机器人目录的完整逐字节镜像，不能直接用它删除后整体覆盖 `/home/unitree/run/g1`。
- 正式服务运行的是根目录 `main_robot.py`，不是 `asr/main_robot.py`；实际导入的是 `asr/robot_act.py`。
- 机器人服务使用 `/usr/bin/python3` 和 `eth0`。MediaPipe 当前只在 Windows `g1_vision` 环境中完整验收，机器人端 Python 版本、CPU 架构、glibc、可用 MediaPipe wheel 和模型加载仍需在部署前只读确认。
- 不要把 MediaPipe 安装进宇树原厂环境、teleimager Conda 环境或未经备份的系统 Python。优先准备独立机器人端虚拟环境，并先做无动作推理性能测试。
- 公司备份中包含现有业务的敏感接口配置。不要在交接文档、终端输出、提交记录或公开仓库中复制其具体值。

## 9. 常用命令

### 9.1 全量单元测试

```powershell
cd <工作区目录>\mediapipe
python -m unittest discover -s . -p "test_*.py"
```

截至交接时共 90 项，全部通过。

### 9.2 本地摄像头识别

```powershell
python local_camera_gesture_test.py
```

`Q` 退出，`R` 复位识别历史。该脚本不会执行 G1 动作。

### 9.3 G1 相机只识别、不动作

```powershell
python g1_camera_gesture_test.py --host 192.168.10.98
```

### 9.4 G1 自动视觉动作

只有在周围空间清空、现场人员确认机器人已经按官方流程进入常规运控模式后运行：

```powershell
python g1_camera_gesture_test.py --host 192.168.10.98 --enable-robot-actions --robot-in-motion-mode
```

缺少任一动作确认参数都会拒绝启动。不要因为上一次运行成功就假设机器人当前仍在运控模式。

### 9.5 单独查看或恢复相机服务

```powershell
python manage_g1_camera_service.py status
python manage_g1_camera_service.py restart
```

该脚本只操作 `video_hub_pc4`，不操作机器人运控服务。

### 9.6 离线验收

```powershell
python validate_hand_images.py --fail-on-error
python validate_gesture_events.py --output-dir outputs\stage6_gesture_event_validation_final --fail-on-error
python validate_wave_rule.py --output-dir outputs\stage6_final_wave_regression --fail-on-error
```

## 10. 已知事实和踩坑记录

### 10.1 相机和性能

1. `VideoClient.GetImageSample()` 不是当前生产取流路线。早期实测约 2～3 FPS；后来独立重启 `video_hub_pc4` 后甚至连续 6 秒收不到帧。
2. 直接让 teleimager 与 `video_hub_pc4` 同时争用 RealSense，会导致 `uvcvideo` 反复重绑、相机重新枚举、启动失败或帧率下降。
3. teleimager 的相机发现逻辑会尝试执行 `sudo modprobe -r uvcvideo` 和重新加载驱动。普通 SSH 会话没有免密 sudo，不要把反复重载驱动当作正常启动方案。
4. teleimager 原 YAML 同时启用 ZMQ 和 WebRTC。当前业务只需要 ZMQ；保留 WebRTC 会把 30 FPS 降到约 13.7 FPS。
5. G1 Wi-Fi 信号和协商速率在测试时充足，MediaPipe 推理也只有约 11 ms；遇到 10 FPS 时先检查相机服务和编码，不要先改识别规则或假设 CPU 不够。
6. ZMQ 使用 `CONFLATE=1`，消费者看到的是最新帧。被 ZMQ 内部覆盖的旧帧无法通过当前 `dropped_frames` 完整统计，因此“丢弃数为 0”不等于上游绝对没有掉帧。
7. 当前服务所有权在消费者内，只适合单主程序。多消费者共享前必须完成独立启动器。

### 10.2 MediaPipe、规则和时间

1. 当前 MediaPipe 在 CPU/XNNPACK 上运行，不是 GPU。推理耗时已满足实时要求，暂时没有迁移 GPU 的必要。
2. MediaPipe `VIDEO` 模式要求时间戳严格递增；统一源应继续使用本地单调时钟并做至少 `+1 ms` 保护。
3. 图像坐标 `x/y` 分别按宽高归一化，横竖屏直接做二维距离会失真。当前特征层已经按实际宽高校正，不能删除。
4. 比心原来要求 12 个样本，约 13 FPS 时在 700 ms 窗口内根本无法满足。当前比心门槛是 350 ms 和 6 个样本；不要恢复为统一 12 帧。
5. 普通拇食指捏合曾产生比心单帧误报，现有“拇食指尖不能直接相贴”和食指末节姿态条件是必要负样本约束。
6. 握手与张掌相似，强透视和横竖屏校正分支来自真实失败样本，不应仅为简化代码而删除。
7. 只允许 `GestureEvent` 触发下游动作；逐帧候选会抖动，不能直接连接机器人。
8. 状态机的 5 秒冷却和 0.5 秒可靠释放用于防止静态动作重复触发。重复动作视频中间必须有明确释放。

### 10.3 机器人动作和安全

1. 固件动作调用返回码为 0 仍需现场观察确认；曾出现返回成功但操作人员第一次没有明确看到握手动作，复测后才记为通过。
2. 旧版 G1 Python SDK 的 `MotionSwitcherClient.CheckMode()` 连续查询会偶发超时。当前自动会话在启动阶段做严格 `ai` 模式预检，动作期间不重复调用不稳定查询，但每次继续校验固件动作白名单。
3. 动作远程总超时曾设置为 15 秒，短于 SDK 重试的最坏耗时，导致尚未执行就超时。当前总超时已提高到 50 秒。
4. 动作期间的新视觉事件会被丢弃，这是安全设计，不是漏识别故障。
5. 动作线程一旦故障会锁存；不要在同一故障会话里继续自动发动作。
6. 退出时必须执行 `release_arm`；不要直接强杀动作进程后立即重新启动另一份动作程序。
7. 任何实机动作前都要重新确认空间清空和当前运控模式，不能把交接时状态当作永久状态。

### 10.4 数据和版本控制

1. 当前 `test_videos` 中的最终文件已经过用户重新录制和覆盖，特别是曾标错的 `wave_6` 与 `diff_1`，以当前磁盘内容为准。
2. `outputs/` 中保存了大量阶段诊断结果，不要在没有确认用途时批量删除。
3. 根 Git 工作区当前还包含历史 YOLO 目录和用户已有修改，但它们不属于本项目后续范围；保持原状，不要覆盖、清理或顺手重构。
4. `mediapipe/` 整体在根仓库中仍显示为未跟踪目录。正式交付前应由用户决定是否将其纳入版本控制。
5. `1.txt` 包含连接信息，不能提交到公开仓库，也不能在终端或文档中打印密码。
6. `robot_g1_backup_20260805` 应视为原始部署基线。集成时保留它不动，另建工作副本；不要在尚未生成变更清单和回滚包时直接把整个目录传回机器人。

## 11. 建议的后续阶段

### P0：建立公司项目集成副本并统一相机服务

保留 `robot_g1_backup_20260805` 原始基线，另建集成工作副本；按第 5 节完成唯一启动器、机器人本地模式和纯订阅源。这是把 MediaPipe 安全接入公司主程序的前置条件。

### P1：替换公司旧手势识别

把 MediaPipe 核心、模型和配置放入集成副本，用其替换实际启用的 `asr/hand_recognition.py`，保持旧生命周期和三个事件回调。当前不迁移 YOLO，也不修改 `asr copy`。同时将仍需实时画面的公司业务改为共享 ZMQ 相机源。

### P2：机器人环境和无动作验收

只读确认机器人 Python、架构和依赖兼容性，创建隔离运行环境。先启动公司主程序中的 MediaPipe，只打印候选状态和最终事件，不执行动作；验证模型加载、帧率、CPU/内存和长时间稳定性。

### P3：多消费者实机验收

至少同时启动 MediaPipe 和一个轻量测试消费者，验证帧率、延迟、退出隔离和服务恢复。建议记录：

- teleimager 实际发布与两个消费者各自处理 FPS。
- JPEG 大小和网络吞吐。
- 两个消费者的最新帧延迟。
- 任一消费者退出前后另一个消费者的连续帧数。
- 启动器退出后 `video_hub_pc4` 的恢复状态。

### P4：增量部署和展厅收尾

- 根据本地集成副本生成明确的新增/修改文件清单，不把 `COPY_MANIFEST.txt` 中跳过的运行数据当作待删除项。
- 在机器人上先备份当前 `/home/unitree/run/g1`，再增量上传；或者上传到版本化新目录并在人工验证后切换服务入口。不要直接删除旧目录后整体覆盖。
- 固化启动、停止、健康检查和故障恢复命令。
- 明确启动顺序：相机启动器 → 视觉消费者 → 可选动作闭环。
- 明确停止顺序：动作消费者 → 其他消费者 → 相机启动器。
- 保存统一日志，避免多个终端难以定位故障。
- 做一次完整的启动、三动作交互、`Q` 退出、手臂释放和相机服务恢复验收。

除非用户改变机位或部署范围，否则下一阶段不需要先扩充识别样本或重写手势规则。

## 12. 下一位开发者的开始清单

1. 阅读本文、`阶段7_G1相机接入说明.md` 和公司基线中的 `COPY_MANIFEST.txt`。
2. 运行 90 项单元测试，确认 MediaPipe 本地基线。
3. 不修改原始 `robot_g1_backup_20260805`，先建立一个清楚命名的集成工作副本。
4. 执行 `manage_g1_camera_service.py status`，只读确认 G1 相机状态，并只读采集机器人 Python、架构、glibc 和可用环境信息。
5. 设计启动器与订阅者拆分，保持现有 `read()/metadata()` 上层接口，并增加机器人本地运行模式。
6. 先写生命周期、并发锁、双订阅者和旧 `HandRecognition` 接口兼容测试，再改公司业务入口。
7. 只改实际启动链中的 `asr/hand_recognition.py` 和必要的 `asr/robot_act.py` 相机接线；不修改 `asr copy`、无关语音导航逻辑、规则阈值、状态机或原厂 `video_hub_pc4` 文件。
8. 实机验证时先只打印识别事件；相机共享稳定并确认只存在一个动作执行路径后，再启用机器人动作。
9. 部署前生成文件级变更清单、机器人端备份和回滚步骤，禁止无清单整目录覆盖。

## 13. 本地文档索引

| 文档 | 内容 |
| --- | --- |
| `MediaPipe手部规则动作识别项目规划.md` | 总体方案、规则设计、阶段计划和当前进度 |
| `环境与单帧验收记录.md` | 环境版本、模型、21 点和 19 张图片检测验收 |
| `阶段2_电脑摄像头实时手部检测说明.md` | 本地摄像头和视频输入 |
| `阶段3_手部特征与主手跟踪说明.md` | 几何特征、质量门控和主手连续性 |
| `阶段4_单手比心规则说明.md` | 比心规则和普通捏合排除过程 |
| `阶段4_挥手轨迹规则说明.md` | 张掌、轨迹跨度和方向变化规则 |
| `阶段4_握手手型规则说明.md` | 握手、张掌区分和宽高比校正 |
| `阶段5_连续确认与防重复状态机说明.md` | 候选、冷却和等待释放 |
| `阶段6_第一轮事件级视频验收记录.md` | 首轮 7/8、补录原因和释放分析 |
| `阶段6_事件级视频最终验收记录.md` | 最终 8/8 和全部回归结果 |
| `比心响应速度校准记录.md` | 低帧率下比心样本数门槛调整 |
| `本地摄像头终端手势测试说明.md` | 本地测试脚本使用方法 |
| `阶段7_G1相机接入说明.md` | G1 teleimager、网络、帧率和卡顿修复 |
| `阶段8_G1预置动作实机验收记录.md` | 动作映射、安全门和自动闭环实测 |

## 14. 交接基线

截至本文生成时：

- 90 项单元测试全部通过。
- 三类图片、视频和 G1 固定视角识别已通过现有验收。
- 三个 G1 预置动作已实机确认。
- 当前单主程序预览约 27.3 FPS。
- G1 原厂 `video_hub_pc4` 已恢复运行。
- teleimager 临时进程和端口已清理。
- 公司二开项目已经确认为正式集成和部署主体，原始本地备份暂未修改。
- 下一步明确为“建立集成副本 → 统一共享相机输入层 → 兼容替换旧 `HandRecognition` → 机器人无动作验收 → 增量部署”，不是重写或整目录覆盖所有代码。
