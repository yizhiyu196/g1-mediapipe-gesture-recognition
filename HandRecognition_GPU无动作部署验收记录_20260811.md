# HandRecognition GPU 无动作部署验收记录

## 2026-08-12 重启后配置更新

机器人重启后重新通过 Wi‑Fi 地址 `192.168.10.98` 核对正式目录，GPU 集成文件和隔离运行时均仍存在，但 `hand_landmarker.num_hands` 为 2。本次重新应用以下正式配置：

```yaml
hand_landmarker:
  num_hands: 1
```

更新前的 YAML 和项目 README 已备份到：

`/home/unitree/run/g1_backup_num_hands_1_20260812_092630`

本地 26 项测试通过后，只更新机器人正式目录和部署暂存目录中的 `config.yaml` 与 `asr/README.md`，没有覆盖其他代码。正式进程 PID 1436 未重启，`G1_HAND_ACTIONS_ENABLED` 未设置，按代码默认值保持为 0；`video_hub_pc4` 正常运行，本次没有启动手势识别或执行机器人动作。

## 2026-08-12 最终动作回调启用

在用户确认机器人当前不处于运控模式后，最终程序改为默认启用 `handshake`、`wave`、`heart` 三个公司动作回调。`G1_HAND_ACTIONS_ENABLED` 的默认值由 0 改为 1，但继续保留显式设置为 0 时的无动作关闭能力。正式动作映射没有新增第二套执行器，仍调用 `RobotAct` 原有握手、挥手和飞吻动作函数。

## 结论

2026-08-11 已完成以下工作：

- 本地集成副本中的 `HandRecognition` 已改为 MediaPipe 正式入口，旧的三个构造参数、`start()`、`stop()`、`on_handshake`、`on_wave`、`on_heart` 保持兼容。
- 推理后端默认按 `gpu -> cpu` 顺序初始化；GPU 初始化失败时会释放失败管线并创建新的 CPU 管线。
- 运行日志会打印实际 MediaPipe 路径、版本、`backend=gpu/cpu`、回退原因、分段 FPS 和推理延迟。
- 旧云端识别代码没有删除，已移入 `asr/legacy_cloud_hand_recognition.py`，正式导入图不可达。
- 机器人正式目录已完成最小文件部署，没有覆盖整套项目。
- 机器人离线 GPU、实时订阅 GPU 和强制 CPU 备用后端均已通过无动作验收。
- 正式 `hand_landmarker.num_hands` 已调整为 1，以提高 CPU 回退速度。
- 正式动作回调尚未启用，正式 `main_robot.py` 进程也没有重启。

## 本地检查

使用 `python` 完成：

- 修改文件的 `py_compile` 静态检查。
- GPU 初始化成功模拟。
- GPU 初始化失败、CPU 自动回退模拟。
- 逐帧候选不触发回调，只有最终 `GestureEvent` 触发一次回调。
- 旧 `HandRecognition(video_client, api_base_url, api_key)` 构造兼容检查。
- 相机纯订阅、单帧拍照、相机服务唯一所有者和生产导入图审计。
- 25 项测试全部通过。
- 本地真实视频 CPU 无动作入口通过。

## 机器人部署

正式项目目录：

`/home/unitree/run/g1`

部署前备份：

`/home/unitree/run/g1_backup_mediapipe_gpu_20260811_172703`

备份中保存了部署前的：

- `asr/robot_act.py`
- `asr/hand_recognition.py`
- `asr/README.md`
- `SHA256SUMS`
- `REPLACED_FILES.txt`

三个备份文件均已使用 `cmp` 与部署前正式文件比对，结果为完全一致。

暂存目录：

`/home/unitree/run/g1_deploy_staging_mediapipe_gpu_20260811_172703`

正式目录只替换了已经备份的 `robot_act.py`、`hand_recognition.py` 和项目 `README.md`，其余 MediaPipe 核心、隔离运行时选择器、共享相机订阅源和验收入口均为新增文件。机器人 Python 3.8 静态编译通过。README 已同步说明所有生产相机消费者使用 teleimager、GPU 优先/CPU 回退和默认无动作模式。

## 离线 GPU 验收

运行时：

- MediaPipe：`0.10.9+g1gpu`
- 实际路径：`/home/unitree/mediapipe_gpu_runtime/mediapipe/__init__.py`
- 实际后端：`gpu`
- GPU Delegate：创建成功
- OpenGL ES：3.2
- GPU：NVIDIA Tegra Orin
- 机器人动作回调：未绑定

使用正式配置 `num_hands=2` 时，1000 帧离线视频窗口约为 50～55 FPS，平均推理延迟约 17～19 ms。部署到正式目录后再次运行 300 帧，结果仍为 `backend=gpu`，末段约 53.95 FPS、平均推理延迟 17.74 ms。

## 实时订阅 GPU 验收

验收时长：90 秒。

相机链路：

`g1_camera_service_launcher.py -> teleimager -> G1TeleimagerCameraSource -> HandRecognition`

结果：

- 状态码：0
- 后端：`gpu`
- 隔离运行时：已生效
- 动作回调：未绑定
- 性能窗口：18 个
- 首个含启动预热窗口：26.88 FPS
- 后续 17 个稳定窗口：29.99～30.00 FPS
- 后续窗口平均：29.999 FPS
- 平均推理延迟范围：10.17～10.43 ms
- 窗口内最大推理延迟：12.76 ms
- 最终手势事件：0 个
- GPU 活跃采样平均占用：约 22.2%
- GPU 活跃采样最高占用：32%
- GPU 最高温度：61.34°C
- 芯片最高温度：64.53°C
- RAM：2449～2664 MB（包含相机服务启动阶段）
- Swap：0

验收结束后的恢复检查：

- `video_hub_pc4` 已重新运行。
- 验收用 teleimager 实例已退出。
- `/home/unitree/teleimager/cam_config_server.yaml` 的 SHA256 与验收前相同：`a7a19b273dbf35839e68c53d8260e89eaa8d5b49b5555e6036a1afd319f60e1b`。
- 正式 `main_robot.py` PID 1440 全程保持运行。
- `tegrastats` 和验收包装进程均已退出。

本地结果文件位于：

`<工作区目录>\mediapipe\机器人无动作验收结果_20260811`

## CPU 备用后端验收

最初使用 `num_hands=2` 在相同隔离 wheel 中设置 `G1_MEDIAPIPE_BACKEND=cpu`，离线运行 120 帧：

- CPU Delegate 初始化成功。
- 实际日志为 `backend=cpu`。
- 稳态约 15.1～15.2 FPS。
- 平均推理延迟约 65 ms。
- 动作回调未绑定。

随后把正式配置改为：

```yaml
hand_landmarker:
  num_hands: 1
```

机器人无动作测试的既有结果：

- CPU 离线 300 帧：预热后约 29.60～30.21 FPS，平均推理约 32.5～33.1 ms。
- CPU 实时 teleimager 30 秒：稳定约 23.85～24.11 FPS，平均推理约 34.3～34.7 ms。
- GPU 离线 300 帧：约 81.34 FPS，平均推理约 10.22 ms。
- 所有测试均为 `actions_bound=false`。

`num_hands=1` 明显改善了 CPU 回退速度；GPU 仍是正式主后端，CPU 保留为降级后端。

## 当前安全状态和下一步

- 正式源文件已经部署，但 PID 1440 没有重启，因此当前内存中的 `RobotAct` 仍是部署前版本。
- 本轮没有通过正式语音入口启动识别，没有调用挥手、握手、比心、语音或其他机器人动作。
- 新版 `RobotAct` 默认 `G1_HAND_ACTIONS_ENABLED=0`，服务以后重启时仍不会绑定三个动作回调。
- 下一步应先在明确保持 `G1_HAND_ACTIONS_ENABLED=0` 的条件下受控重启正式服务，确认正式启动链加载新文件；动作回调的恢复应作为单独步骤，在现场具备动作安全条件并得到确认后执行。

## 快速回退依据

如需回退三个被替换的正式文件，来源为：

```bash
cp /home/unitree/run/g1_backup_mediapipe_gpu_20260811_172703/asr/robot_act.py /home/unitree/run/g1/asr/robot_act.py
cp /home/unitree/run/g1_backup_mediapipe_gpu_20260811_172703/asr/hand_recognition.py /home/unitree/run/g1/asr/hand_recognition.py
cp /home/unitree/run/g1_backup_mediapipe_gpu_20260811_172703/asr/README.md /home/unitree/run/g1/asr/README.md
```

回退后仍需由现场人员按正式服务管理方式受控重启，才能让运行进程重新加载旧文件。新增文件不影响旧导入链，可在确认无需保留后再单独清理。

## 2026-08-12 最终程序上线状态

根据用户确认，最终程序已经恢复手势识别后的正式动作回调。本次采用最小文件更新和独立 systemd 相机服务，没有覆盖整套项目。

最终动作映射如下：

- `handshake`：调用原有握手动作处理函数；
- `wave`：调用原有挥手动作处理函数；
- `heart`：调用原有飞吻动作处理函数。

`RobotAct` 默认启用上述回调，正式服务同时显式设置：

```ini
Environment=G1_HAND_ACTIONS_ENABLED=1
Environment=G1_MEDIAPIPE_BACKEND=auto
Environment=G1_CAMERA_HOST=127.0.0.1
```

仍保留紧急关闭能力：把 `G1_HAND_ACTIONS_ENABLED` 显式设为 `0` 后重启主服务，即可恢复无动作识别模式。

相机启动链已经改为：

`unitree-camera.service -> g1_camera_service_launcher.py -> teleimager -> 纯订阅图像消费者`

`unitree-robot.service` 通过 `Wants` 和 `After` 依赖 `unitree-camera.service`，相机启动器持续管理 teleimager、YAML、独占锁和 `video_hub_pc4`。主程序及其他消费者退出时只关闭自己的订阅连接。

部署前备份位于：

`/home/unitree/run/g1_backup_enable_hand_actions_20260812_093402`

最终受控重启后的只读核对结果：

- `unitree-camera.service`：`active`、`enabled`、`NRestarts=0`；
- `unitree-robot.service`：`active`、`enabled`、`NRestarts=0`，新进程 PID 为 7064；
- teleimager 服务日志显示“G1 teleimager 共享相机服务已就绪”；
- 正式配置保持 `hand_landmarker.num_hands: 1`；
- GPU 优先、CPU 自动回退逻辑保持不变；
- 本地 27 项回归测试全部通过；
- 本轮部署没有主动启动手势识别，也没有人为触发握手、挥手或飞吻动作。

正式使用时，原有“开始识别”入口会创建并启动新的 MediaPipe `HandRecognition`。只有稳定后的最终 `GestureEvent` 才会触发对应动作回调；原有“停止识别”入口继续负责停止识别和释放该消费者的订阅连接。

## 2026-08-12 常驻相机冷启动与多消费者联调

机器人重启后的首次检查确认 `unitree-camera.service` 和 `unitree-robot.service` 均能自动启动，但厂商 `master_service.service` 会在 teleimager 就绪后延迟拉起 `video_hub_pc4`。因此在原有启动时暂停逻辑之外增加了两层约束：

- `unitree-camera.service` 使用 `Wants/After=master_service.service`，把厂商服务加入同一启动事务并等待其完成；
- `g1_camera_service_launcher.py` 在整个生命周期每 0.25 秒检查一次 `video_hub_pc4`，发现后立即通过 `mscli stopservice` 暂停；如果停止失败，则终止本轮 teleimager 并交给 systemd 重启，避免双服务长期争抢相机。

启动器仍保留原有恢复语义：只要本轮曾暂停 `video_hub_pc4`，退出时就通过 `mscli startservice` 恢复；没有删除厂商服务。

部署前备份：

`/home/unitree/run/g1_backup_camera_cold_boot_20260812_101344`

部署暂存目录：

`/home/unitree/run/g1_deploy_camera_cold_boot_20260812_101344`

最终整机冷启动使用 systemd 单调时间核对，排除了联网校时对墙上时钟的影响：

- `master_service.service`：26633583 微秒；
- `unitree-camera.service`：26635967 微秒；
- `unitree-robot.service`：31642951 微秒。

最终顺序严格为 `master_service -> unitree-camera.service -> unitree-robot.service`。相机服务和主程序均为 `active/enabled`、`NRestarts=0`；teleimager 持续运行，`video_hub_pc4` 已停止；正式配置仍为 `num_hands: 1`。

三消费者实机联调同时运行以下入口：

- 无动作 `HandRecognition`，没有绑定任何机器人动作回调；
- 正式 `RobotAct.capture_image()` 单帧拍照；
- 独立 teleimager 预览订阅，退出时只关闭自身 ZMQ socket。

35 秒联调结果：

- 状态：`ok`，实际后端为隔离 GPU 运行时；
- MediaPipe 首个预热窗口 28.36 FPS，后续稳定窗口约 29.81～30.00 FPS；
- MediaPipe 平均推理延迟约 10.48～10.68 ms；
- 预览消费者运行 20.07 秒，收到 602 帧，约 30.00 FPS，丢帧计数为 0；
- `RobotAct.capture_image()` 成功保存 `/tmp/g1_multi_consumer_capture_20260812.jpg`，大小 246492 字节；
- 预览消费者退出后 MediaPipe 继续正常运行；
- 联调脚本退出后 teleimager 和机器人主程序 PID 保持稳定，`video_hub_pc4` 未重新出现；
- 本轮没有绑定或触发握手、挥手、飞吻等机器人动作。

机器人端机器可读联调日志：

`/home/unitree/run/g1/multi_consumer_validation_20260812.log`

## 2026-08-12 最终代码加固

部署后代码审计发现并修复以下边界：

- ASR 调度锁与动作执行锁分离；智能体动作、特殊语音动作、MediaPipe 手势动作、循环动作和后台图片播报共用 `RobotAct.execution_lock`，避免音频和手臂客户端跨线程并发；
- 开始和停止识别不会持有动作锁等待识别线程，消除停止过程与手势回调互相等待的风险；正式识别停止等待上限调整为 15 秒，以覆盖正在完成的单次动作回调；
- “开始识别”现在等待 teleimager 和 GPU/CPU 后端真正初始化成功后才播报成功，失败时会清理消费者并播报失败；
- `unitree-camera.service` 改为 `Restart=always`，覆盖 teleimager 意外以状态码 0 退出；
- 智能体接口地址和密钥迁移到 `/home/unitree/.config/g1/robot.env`，权限为 `600`，正式源码与新日志不再保存或打印明文密钥；
- 可能包含旧密钥输出的历史 `robot.log` 已移动到本轮权限受限备份目录，文件权限为 `600`。

本轮部署前备份：

`/home/unitree/run/g1_backup_final_hardening_20260812_104748`

备份目录权限为 `700`，部署暂存目录为：

`/home/unitree/run/g1_deploy_final_hardening_20260812_104748`

本地最终回归共 29 项，全部通过；机器人 Python 3.8 静态编译和 systemd unit 校验通过。最终七个关键部署文件与本地集成副本 SHA256 逐项一致。

无动作最终状态：

- `unitree-robot.service`：PID 82403，`active/running`，`NRestarts=0`；
- `unitree-camera.service`：PID 1980，`active/running`，`NRestarts=0`，`Restart=always`；
- teleimager 配置端口 60000、图像端口 55555 正常监听；
- `video_hub_pc4` 保持停止；
- 正式配置保持 `num_hands: 1`；
- 正式源码扫描没有 `gpustack_`、`fastgpt-` 或打印密钥语句；
- 新 `robot.log` 没有 Traceback 或明文密钥；
- 本轮没有启动手势识别，没有绑定测试回调，也没有触发任何机器人动作。

由于密钥曾经存在于旧源码和旧日志中，迁移环境文件只能阻止继续暴露，不能让已经暴露的旧值失效。应在对应接口管理端轮换当前密钥；轮换时只更新 `/home/unitree/.config/g1/robot.env`，无需再次修改源码。
