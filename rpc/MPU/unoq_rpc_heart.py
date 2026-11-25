# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import time
from pathlib import Path
from rpc_base import ArduinoBridge

def main():
    bridge = ArduinoBridge()
    try: 
        for idx in range(10):
            print(f"Flash Heart calling MCU function -> {bridge.call('flash_heart')}")
            print(f"idx={idx}")
            time.sleep(2)
    finally:
        bridge.close()

if __name__ == "__main__":
    main()
