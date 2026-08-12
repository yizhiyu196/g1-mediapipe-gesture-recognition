#!/usr/bin/env bash

# 使用已有视频持续验证 GPU 推理，不读取相机，也不导入机器人动作模块。
set -eu

BUILD_ROOT="/home/unitree/mediapipe_gpu_build_0_10_9"
TEST_DATA_DIR="${BUILD_ROOT}/test_data"
RESULT_DIR="${BUILD_ROOT}/test_results"
TEST_NAME="gpu_wave_20000_recheck_20260811"
JSON_PATH="${RESULT_DIR}/${TEST_NAME}.json"
STDOUT_LOG="${RESULT_DIR}/${TEST_NAME}.log"
TEGRA_LOG="${RESULT_DIR}/${TEST_NAME}_tegrastats.log"
STATUS_PATH="${RESULT_DIR}/${TEST_NAME}.status"
TEGRAPID=""

cleanup() {
    status=$?
    trap - EXIT INT TERM
    if [ -n "${TEGRAPID}" ] && kill -0 "${TEGRAPID}" 2>/dev/null; then
        kill "${TEGRAPID}" 2>/dev/null || true
        wait "${TEGRAPID}" 2>/dev/null || true
    fi
    printf '%s\n' "${status}" > "${STATUS_PATH}"
    exit "${status}"
}

trap cleanup EXIT INT TERM

mkdir -p "${RESULT_DIR}"
printf '%s\n' "running" > "${STATUS_PATH}"

/usr/bin/tegrastats --interval 500 --logfile "${TEGRA_LOG}" &
TEGRAPID=$!

env \
    PYTHONPATH=/home/unitree/mediapipe_gpu_runtime \
    MPLBACKEND=Agg \
    nice -n 5 \
    /usr/bin/python3 "${TEST_DATA_DIR}/benchmark_mediapipe_delegate.py" \
        --delegate gpu \
        --model "${TEST_DATA_DIR}/hand_landmarker.task" \
        --video "${TEST_DATA_DIR}/wave_1.mp4" \
        --num-hands 1 \
        --warmup-frames 50 \
        --measure-frames 20000 \
        --window-frames 1000 \
        --output "${JSON_PATH}" \
        > "${STDOUT_LOG}" 2>&1
