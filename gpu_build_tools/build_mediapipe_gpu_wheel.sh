#!/usr/bin/env bash
# 编译启用 EGL/GLES GPU 支持的 MediaPipe 0.10.9 ARM64 wheel。

set -euo pipefail

readonly BUILD_ROOT="/home/unitree/mediapipe_gpu_build_0_10_9"
readonly SOURCE_DIR="$BUILD_ROOT/source"
readonly VENV_DIR="$BUILD_ROOT/venv"
readonly LOG_DIR="$BUILD_ROOT/logs"
readonly STATUS_FILE="$BUILD_ROOT/build.status"

mkdir -p "$LOG_DIR"
trap 'printf "%s\n" "$?" > "$STATUS_FILE"' EXIT

export PATH="$BUILD_ROOT/bin:$PATH"
export TMPDIR="$BUILD_ROOT/tmp"
export MEDIAPIPE_DISABLE_GPU=0
export PROTOC="$BUILD_ROOT/protoc/bin/protoc"

source "$VENV_DIR/bin/activate"
cd "$SOURCE_DIR"

test "$(uname -m)" = "aarch64"
test "$(python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')" = "3.8"
test "$(python -c 'import packaging; print(packaging.__version__)')" = "24.2"
test "$(cat .bazelversion)" = "6.1.1"
test -x "$PROTOC"
test "$($PROTOC --version)" = "libprotoc 3.19.1"
grep -Fq '@//third_party:rules_foreign_cc_0_9_0_py_runtime_files.diff' WORKSPACE
grep -Fq '":opencv_linux_aarch64": ["libtegra_hal.a"]' third_party/BUILD

if [[ -f "$SOURCE_DIR/mediapipe/__init__.py.backup" ]]; then
    python setup.py restore
fi

rm -f "$STATUS_FILE"
nice -n 10 python setup.py bdist_wheel

wheel_path="$(find "$SOURCE_DIR/dist" -maxdepth 1 -type f -name '*.whl' -print -quit)"
test -n "$wheel_path"
cp -f "$wheel_path" "$BUILD_ROOT/artifacts/"
sha256sum "$wheel_path" > "$BUILD_ROOT/artifacts/$(basename "$wheel_path").sha256"

printf "GPU wheel 编译完成：%s\n" "$wheel_path"
