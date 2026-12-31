#!/usr/bin/env bash
# Run from the OpenWrt source root, before make defconfig.
set -euo pipefail
./scripts/feeds update -a
./scripts/feeds install -a
