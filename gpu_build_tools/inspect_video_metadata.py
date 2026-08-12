#!/usr/bin/env python3
"""读取视频文件的分辨率、帧率和帧数，不访问相机设备。"""

import json
from pathlib import Path
import sys

import cv2


video_path = Path(sys.argv[1]).resolve()
capture = cv2.VideoCapture(str(video_path))
if not capture.isOpened():
    raise RuntimeError(f"无法打开视频文件：{video_path}")

try:
    result = {
        "path": str(video_path),
        "width": int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
        "height": int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)),
        "fps": float(capture.get(cv2.CAP_PROP_FPS)),
        "frame_count": int(capture.get(cv2.CAP_PROP_FRAME_COUNT)),
    }
finally:
    capture.release()

print(json.dumps(result, ensure_ascii=False, sort_keys=True))
