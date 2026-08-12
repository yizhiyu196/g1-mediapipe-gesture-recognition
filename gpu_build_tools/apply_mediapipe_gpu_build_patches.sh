#!/usr/bin/env bash
# 将 G1 ARM64 构建补丁以可复现方式接入 MediaPipe 0.10.9 源码。

set -euo pipefail

readonly BUILD_ROOT="/home/unitree/mediapipe_gpu_build_0_10_9"
readonly SOURCE_DIR="$BUILD_ROOT/source"
readonly SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly RULES_PATCH_NAME="rules_foreign_cc_0_9_0_py_runtime_files.diff"
readonly WORKSPACE_PATCH_NAME="mediapipe_0_10_9_rules_foreign_cc_workspace.diff"
readonly OPENCV_PATCH_NAME="mediapipe_0_10_9_opencv_carotene_aarch64.diff"

test -f "$SOURCE_DIR/WORKSPACE"
test -f "$SCRIPT_DIR/$RULES_PATCH_NAME"
test -f "$SCRIPT_DIR/$WORKSPACE_PATCH_NAME"
test -f "$SCRIPT_DIR/$OPENCV_PATCH_NAME"

install -m 0644 \
    "$SCRIPT_DIR/$RULES_PATCH_NAME" \
    "$SOURCE_DIR/third_party/$RULES_PATCH_NAME"
install -m 0644 \
    "$SCRIPT_DIR/$OPENCV_PATCH_NAME" \
    "$SOURCE_DIR/third_party/$OPENCV_PATCH_NAME"

if ! grep -Fq "@//third_party:$RULES_PATCH_NAME" "$SOURCE_DIR/WORKSPACE"; then
    patch --directory="$SOURCE_DIR" --strip=1 \
        < "$SCRIPT_DIR/$WORKSPACE_PATCH_NAME"
fi

if ! grep -Fq 'name = "opencv_linux_aarch64"' "$SOURCE_DIR/third_party/BUILD"; then
    patch --directory="$SOURCE_DIR" --strip=1 \
        < "$SCRIPT_DIR/$OPENCV_PATCH_NAME"
fi

grep -Fq 'name = "rules_foreign_cc"' "$SOURCE_DIR/WORKSPACE"
grep -Fq 'patch_args = ["-p1"]' "$SOURCE_DIR/WORKSPACE"
grep -Fq "@//third_party:$RULES_PATCH_NAME" "$SOURCE_DIR/WORKSPACE"
grep -Fq '"OPENCV_3P_LIB_INSTALL_PATH": "lib"' "$SOURCE_DIR/third_party/BUILD"
grep -Fq '":opencv_linux_aarch64": ["libtegra_hal.a"]' "$SOURCE_DIR/third_party/BUILD"

printf "MediaPipe GPU 构建补丁已接入：%s、%s\n" \
    "$RULES_PATCH_NAME" \
    "$OPENCV_PATCH_NAME"
