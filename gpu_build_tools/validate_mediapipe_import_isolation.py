#!/usr/bin/env python3
"""输出当前 Python 实际导入的 MediaPipe 路径与版本。"""

import json
import os
import sys

import mediapipe


result = {
    "python": sys.executable,
    "pythonpath": os.environ.get("PYTHONPATH"),
    "mediapipe_version": mediapipe.__version__,
    "mediapipe_file": mediapipe.__file__,
}

print(json.dumps(result, ensure_ascii=False, sort_keys=True))
