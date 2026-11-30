#!/usr/bin/env bash
# Contract: bash integrate_susfs.sh KERNEL_TREE NOVA_TREE
# Bounded application only. No downloads, config changes, builds, pushes or device access.
BUNDLE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
exec python3 "$BUNDLE/apply_susfs.py" "$@"
