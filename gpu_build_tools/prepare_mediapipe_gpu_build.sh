#!/usr/bin/env bash
# 在 G1 上准备隔离的 MediaPipe 0.10.9 GPU wheel 构建环境。

set -euo pipefail

readonly BUILD_ROOT="/home/unitree/mediapipe_gpu_build_0_10_9"
readonly SOURCE_DIR="$BUILD_ROOT/source"
readonly VENV_DIR="$BUILD_ROOT/venv"
readonly BIN_DIR="$BUILD_ROOT/bin"
readonly LOG_DIR="$BUILD_ROOT/logs"
readonly SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly BAZEL_URL="https://releases.bazel.build/6.1.1/release/bazel-6.1.1-linux-arm64"
readonly BAZEL_SHA_URL="${BAZEL_URL}.sha256"
readonly STATUS_FILE="$BUILD_ROOT/prepare.status"

mkdir -p \
    "$BIN_DIR" \
    "$BUILD_ROOT/tmp" \
    "$BUILD_ROOT/bazel_cache" \
    "$BUILD_ROOT/repository_cache" \
    "$BUILD_ROOT/artifacts" \
    "$LOG_DIR"

rm -f "$STATUS_FILE"
trap 'printf "%s\n" "$?" > "$STATUS_FILE"' EXIT

{
    date --iso-8601=seconds
    uname -a
    /usr/bin/python3 --version
    /usr/bin/python3 -m pip show mediapipe numpy protobuf
    df -h /home
    free -h
} > "$BUILD_ROOT/environment_before_build.txt"

if [[ ! -x "$BIN_DIR/bazel-real" ]]; then
    curl \
        --fail \
        --location \
        --retry 8 \
        --connect-timeout 20 \
        "$BAZEL_URL" \
        --output "$BIN_DIR/bazel-real.part"
    curl \
        --fail \
        --location \
        --retry 8 \
        --connect-timeout 20 \
        "$BAZEL_SHA_URL" \
        --output "$BIN_DIR/bazel-real.sha256"

    expected_sha="$(awk '{print $1}' "$BIN_DIR/bazel-real.sha256")"
    actual_sha="$(sha256sum "$BIN_DIR/bazel-real.part" | awk '{print $1}')"
    if [[ "$expected_sha" != "$actual_sha" ]]; then
        echo "Bazel SHA-256 校验失败" >&2
        exit 1
    fi

    mv "$BIN_DIR/bazel-real.part" "$BIN_DIR/bazel-real"
    chmod 0755 "$BIN_DIR/bazel-real"
fi

install -m 0755 /tmp/codex_g1_bazel_wrapper "$BIN_DIR/bazel"
export PATH="$BIN_DIR:$PATH"
bazel --version

if [[ ! -f "$SOURCE_DIR/.bazelversion" ]]; then
    git clone \
        --depth 1 \
        --branch v0.10.9 \
        https://github.com/google-ai-edge/mediapipe.git \
        "$SOURCE_DIR"
fi

cd "$SOURCE_DIR"
if [[ -d .git ]]; then
    git describe --tags --always
    source_commit="$(git rev-parse HEAD)"
else
    source_commit="$(cat .g1_source_commit)"
    test "$source_commit" = "4237b765ce95af0813de4094ed1e21a67bad2a5f"
    echo "v0.10.9（已验证源码归档）"
fi
test "$(cat .bazelversion)" = "6.1.1"

"$SCRIPT_DIR/apply_mediapipe_gpu_build_patches.sh"

if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    /usr/bin/python3 -m venv --system-site-packages "$VENV_DIR"
fi

source "$VENV_DIR/bin/activate"
python -m pip install \
    --upgrade \
    "pip==24.3.1" \
    "setuptools==75.3.2" \
    "packaging==24.2" \
    "wheel==0.45.1"

python -c 'import numpy, google.protobuf; assert numpy.__version__ == "1.24.4"; assert google.protobuf.__version__ == "3.20.3"'
python -c 'import packaging; assert packaging.__version__ == "24.2"'

if grep -q "^__version__ = 'dev'$" setup.py; then
    sed -i "s/^__version__ = 'dev'$/__version__ = '0.10.9+g1gpu'/" setup.py
fi
grep -q "^__version__ = '0.10.9+g1gpu'$" setup.py

printf "%s\n" "$source_commit" > "$BUILD_ROOT/mediapipe_commit.txt"
bazel --version > "$BUILD_ROOT/bazel_version.txt"
printf "构建环境准备完成：%s\n" "$BUILD_ROOT"
