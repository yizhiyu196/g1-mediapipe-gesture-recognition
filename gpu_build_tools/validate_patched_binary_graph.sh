#!/usr/bin/env bash
# 单独重跑曾被 rules_foreign_cc 阻塞的首个 binary graph 目标。

set -euo pipefail

readonly BUILD_ROOT="/home/unitree/mediapipe_gpu_build_0_10_9"
readonly SOURCE_DIR="$BUILD_ROOT/source"
readonly VENV_DIR="$BUILD_ROOT/venv"
readonly STATUS_FILE="$BUILD_ROOT/binary_graph_patch_validation.status"
readonly TARGET="mediapipe/modules/face_detection/face_detection_short_range_cpu.binarypb"

rm -f "$STATUS_FILE"
trap 'printf "%s\n" "$?" > "$STATUS_FILE"' EXIT

export PATH="$BUILD_ROOT/bin:$PATH"
export TMPDIR="$BUILD_ROOT/tmp"
export MEDIAPIPE_DISABLE_GPU=0
export PROTOC="$BUILD_ROOT/protoc/bin/protoc"

source "$VENV_DIR/bin/activate"
cd "$SOURCE_DIR"

test -x "$PROTOC"
test "$($PROTOC --version)" = "libprotoc 3.19.1"
test "$(cat .bazelversion)" = "6.1.1"
grep -Fq '@//third_party:rules_foreign_cc_0_9_0_py_runtime_files.diff' WORKSPACE

date --iso-8601=seconds
printf "开始单独验证目标：%s\n" "$TARGET"

nice -n 10 bazel build \
    --compilation_mode=opt \
    --copt=-DNDEBUG \
    --action_env="PYTHON_BIN_PATH=$VENV_DIR/bin/python" \
    --copt=-DTFLITE_GPU_EXTRA_GLES_DEPS \
    --copt=-DMEDIAPIPE_OMIT_EGL_WINDOW_BIT \
    --copt=-DMESA_EGL_NO_X11_HEADERS \
    --copt=-DEGL_NO_X11 \
    --define=OPENCV=source \
    "$TARGET"

test -f "$SOURCE_DIR/bazel-bin/$TARGET"
printf "目标验证成功：%s\n" "$SOURCE_DIR/bazel-bin/$TARGET"
date --iso-8601=seconds
