# G1 MediaPipe 手势识别

基于 MediaPipe Hand Landmarker 的实时手势识别项目。系统从普通摄像头、视频文件或 Unitree G1 头部相机读取画面，提取 21 个手部关键点，通过几何规则、主手跟踪和事件状态机识别三类交互动作：

- `wave`：挥手；
- `handshake`：握手手型；
- `heart`：单手比心。

识别默认只输出事件。连接 Unitree G1 时，可以在双重显式安全开关下将事件映射为机器人预置动作。

## 主要特点

- 全程本地推理，不依赖云端视觉接口；
- 同时利用图像坐标和世界坐标构造归一化几何特征；
- 主手连续跟踪，降低双手或进出画面时的身份跳变；
- 连续确认、冷却和释放状态机，避免逐帧误触发和重复触发；
- 支持本地摄像头、视频文件及 G1 `teleimager` ZMQ 图像流；
- G1 动作白名单、单工作线程调度和故障锁存；
- 保留从单帧验证到 G1 实机验收的中文过程文档。

## 处理流程

```mermaid
flowchart LR
    A["摄像头 / 视频 / G1 图像流"] --> B["MediaPipe Hand Landmarker"]
    B --> C["21 点坐标与左右手分类"]
    C --> D["手部特征与质量门控"]
    D --> E["主手跟踪"]
    E --> F["比心 / 挥手 / 握手规则"]
    F --> G["连续确认与防重复状态机"]
    G --> H["GestureEvent"]
    H -. "显式启用" .-> I["G1 动作调度器"]
```

## 快速开始

项目在 Windows Python 3.11 环境验证过 CPU 识别链路；G1 的自定义 GPU 构建记录基于 Linux aarch64 和 Python 3.8。建议先用与 `requirements.txt` 一致的独立环境运行。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Linux 或 macOS 激活环境：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

仓库包含官方 `models/hand_landmarker.task` 模型。若文件缺失，可重新下载：

```powershell
Invoke-WebRequest -Uri "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task" -OutFile "models/hand_landmarker.task"
```

启动本地摄像头识别：

```powershell
python local_camera_gesture_test.py --camera 0
```

无预览运行 300 帧：

```powershell
python local_camera_gesture_test.py --camera 0 --frames 300 --no-preview
```

处理自己的视频：

```powershell
python local_camera_gesture_test.py --video "<视频路径>"
```

## 测试

运行不依赖个人测试影像的单元测试：

```powershell
python -m unittest discover -v
```

离线图片和视频验收脚本分别为 `validate_hand_images.py`、`validate_hand_videos.py` 和 `validate_gesture_events.py`。出于隐私和仓库体积考虑，原始测试图片、视频与生成结果没有纳入开源仓库；请自行建立 `test_images/`、`test_videos/`，或通过命令行传入其他目录。

## G1 使用方式

通过环境变量提供连接信息，不要把密码写入代码、文档或提交到 Git：

```powershell
$env:G1_SSH_HOST = "<机器人地址>"
$env:G1_SSH_USER = "<SSH 用户>"
$env:G1_SSH_PASSWORD = "<SSH 密码>"
python g1_camera_gesture_test.py --transport teleimager --no-preview
```

`g1_ssh_askpass.cmd` 只把当前进程的 `G1_SSH_PASSWORD` 环境变量交给 OpenSSH，不包含密码常量。

机器人动作默认关闭。只有在现场安全条件满足、机器人已进入常规运控模式时，才同时使用以下两个参数：

```powershell
python g1_camera_gesture_test.py --enable-robot-actions --robot-in-motion-mode
```

动作映射和安全边界详见[阶段 8 实机验收记录](./阶段8_G1预置动作实机验收记录.md)。

## 核心文件

| 文件 | 作用 |
| --- | --- |
| `config.yaml` | 识别、跟踪和状态机阈值的统一配置 |
| `hand_landmarker.py` | 模型加载、关键点标准化和绘制 |
| `hand_features.py` | 几何特征、手指状态和质量门控 |
| `hand_tracker.py` | 主手选择、连续匹配和丢失处理 |
| `gesture_recognizer.py` | 三类规则候选与证据输出 |
| `gesture_state_machine.py` | 连续确认、冷却、防重复和释放 |
| `local_camera_gesture_test.py` | 本地摄像头或视频识别入口 |
| `g1_teleimager_source.py` | G1 teleimager 与 ZMQ 图像源 |
| `g1_camera_gesture_test.py` | G1 实时识别与可选动作闭环入口 |
| `g1_robot_action.py` | G1 预置动作白名单和远程调用 |
| `g1_action_dispatcher.py` | 单工作线程动作调度和故障锁存 |
| `gpu_build_tools/` | aarch64 GPU 版 MediaPipe 构建脚本与补丁 |

## 过程文档

推荐按下面的顺序阅读：

1. [项目规划](./MediaPipe手部规则动作识别项目规划.md)
2. [环境与单帧验收记录](./环境与单帧验收记录.md)
3. [阶段 2：电脑摄像头实时检测](./阶段2_电脑摄像头实时手部检测说明.md)
4. [阶段 3：手部特征与主手跟踪](./阶段3_手部特征与主手跟踪说明.md)
5. [阶段 4：单手比心规则](./阶段4_单手比心规则说明.md)
6. [阶段 4：挥手轨迹规则](./阶段4_挥手轨迹规则说明.md)
7. [阶段 4：握手手型规则](./阶段4_握手手型规则说明.md)
8. [阶段 5：连续确认与防重复状态机](./阶段5_连续确认与防重复状态机说明.md)
9. [阶段 6：第一轮事件级视频验收](./阶段6_第一轮事件级视频验收记录.md)
10. [阶段 6：事件级视频最终验收](./阶段6_事件级视频最终验收记录.md)
11. [本地摄像头终端测试](./本地摄像头终端手势测试说明.md)
12. [比心响应速度校准](./比心响应速度校准记录.md)
13. [阶段 7：G1 相机接入](./阶段7_G1相机接入说明.md)
14. [阶段 8：G1 预置动作实机验收](./阶段8_G1预置动作实机验收记录.md)
15. [项目交接文档](./MediaPipe手部动作识别项目交接文档.md)
16. [GPU 版构建交接文档](./MediaPipe_GPU版构建交接文档_20260811.md)
17. [GPU 版编译暂停记录](./MediaPipe_GPU版编译暂停记录_20260811.md)
18. [GPU 无动作部署验收记录](./HandRecognition_GPU无动作部署验收记录_20260811.md)

## 数据、隐私与仓库范围

`.gitignore` 明确排除了个人测试影像、视频、验收输出、机器人部署快照、下载缓存、编译 wheel 和日志。它们仍保留在本地工作目录，但不会进入 Git 历史。公开提交前应继续确认新素材已获得发布授权。

项目仅在固定展厅机位、相机视角和光照条件下完成现场验收；现有结果不代表通用场景准确率。改变机位、视角、光照或交互区域后，应重新执行图片、视频和实机验收。

## 许可证与第三方组件

本项目以 [Apache License 2.0](./LICENSE) 开源。MediaPipe 软件本身采用 Apache License 2.0；模型、Unitree SDK 与其他依赖的权利仍归各自权利人所有，详情见[第三方组件说明](./第三方组件说明.md)。

