#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

# Runtime environment for the RF-DETR HTP/CPU split demo (live_camera_demo.py and the
# persistent qnn_executor_runner / xnnpack_executor_runner processes it drives).
#
# SOURCE this, don't execute it -- env vars set inside an executed script's subshell
# vanish the moment that subshell exits, so `./set_runtime_env.sh` silently does nothing:
#
#   source platforms/ventuno_q/setup/set_runtime_env.sh
#
# This is RUNTIME-only. It does NOT set QNN_SDK_ROOT or anything else needed to build
# ExecuTorch itself -- that's a separate, one-time step, see ../runners/README.md. Keeping
# these apart on purpose: an env that has both build-time and runtime vars set makes it
# easy to hide a real "runtime env isn't actually configured" problem behind a build-time
# var that happens to also be set.

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  echo "set_runtime_env.sh must be sourced, not executed:" >&2
  echo "  source ${BASH_SOURCE[0]}" >&2
  exit 1
fi

# Hexagon HTP skel library (libQnnHtpV75Skel.so) resolves from here on this board.
# Two other candidate locations exist (the QAIRT SDK's own hexagon-v75 copy, and
# /usr/share/qcom/qcs8300/.../dsp/cdsp/) and do NOT work -- confirmed during the
# persistent-runner work this project went through. Don't "simplify" this path without
# re-confirming against a real HTP inference, not just a clean process exit.
export ADSP_LIBRARY_PATH=/usr/lib/dsp/cdsp

# QNN system libraries (libQnnSystem.so, libQnnHtp.so, libQnnHtpPrepare.so) live here.
export LD_LIBRARY_PATH=/usr/lib${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}

export EXECUTORCH_ROOT=/home/arduino/derrjohn_local/git/executorch

# Lets `import executorch...` resolve against the source checkout (this board's
# ExecuTorch is built from source, not installed as a wheel) rather than failing
# with ModuleNotFoundError.
export PYTHONPATH="${EXECUTORCH_ROOT}/..${PYTHONPATH:+:${PYTHONPATH}}"

for d in "$ADSP_LIBRARY_PATH" "$EXECUTORCH_ROOT"; do
  if [[ ! -d "$d" ]]; then
    echo "warning: $d does not exist -- env is set but almost certainly wrong" >&2
  fi
done

echo "Runtime env set:"
echo "  ADSP_LIBRARY_PATH=$ADSP_LIBRARY_PATH"
echo "  LD_LIBRARY_PATH=$LD_LIBRARY_PATH"
echo "  EXECUTORCH_ROOT=$EXECUTORCH_ROOT"
echo "  PYTHONPATH=$PYTHONPATH"
