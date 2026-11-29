#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
picasso / Linux 4.19.113 · 锁定 SukiSU-Ultra commit 的构建补丁
基线: xingyiqaq/sukisu-kernel-builder @ ef3799611a2057b7a7066dd5a4873afd5ab9536d
原则: 只做纯新增，不删除、不改写上游任何一行。

三处接线（缺一不可，否则输入传不到 build.sh）:
  A. .github/workflows/build.yml  workflow_dispatch.inputs  新增 picasso_ultra_commit
  B. .github/workflows/build.yml  workflow_call.inputs      新增同名输入
  C. .github/workflows/build.yml  构建步骤 env              新增 PICASSO_ULTRA_COMMIT
  D. build.sh                     builtin 克隆后锁定 commit
"""
import sys, io, os

ULTRA = "1cfa57340590971cba7521ed536da8ebbedc5f0a"

# A: workflow_dispatch 输入表锚点（dry_run 之后、publish 之前）
YML_DISPATCH_ANCHOR = """      dry_run:
        description: '演练模式: 只打印任务不编译(调试用)'
        required: false
        type: boolean
        default: false
"""
YML_DISPATCH_ADD = """      picasso_ultra_commit:
        description: '仅 picasso 4.19.113 用: 锁定 SukiSU-Ultra commit(留空=跟随 builtin 分支 HEAD)'
        required: false
        type: string
        default: ''
"""

# B: workflow_call 输入表锚点（与 dispatch 的 dry_run 段落结构不同，无 description）
YML_CALL_ANCHOR = """      dry_run:
        required: false
        type: boolean
        default: false
"""
YML_CALL_ADD = """      picasso_ultra_commit:
        required: false
        type: string
        default: ''
"""

# C: 构建步骤 env 锚点
YML_ENV_ANCHOR = """          DRY_RUN: ${{ inputs.dry_run }}
"""
YML_ENV_ADD = """          PICASSO_ULTRA_COMMIT: ${{ inputs.picasso_ultra_commit }}
"""

# D: build.sh 克隆后锁定
SH_ANCHOR = """      if ! git clone --depth 1 -b "$KSU_BRANCH" "$SUKISU_REPO" KernelSU; then
        die "SukiSU 源码克隆失败"
      fi
"""
SH_ADD = """      # picasso 4.19.113: 锁定到指定 commit（旧 Ultra 线），不走 builtin 分支 HEAD
      if [ -n "${PICASSO_ULTRA_COMMIT:-}" ]; then
        info "锁定 SukiSU commit: $PICASSO_ULTRA_COMMIT"
        if ! git fetch --depth 1 origin "$PICASSO_ULTRA_COMMIT" >>"$LOG_FILE" 2>&1; then
          die "SukiSU 指定 commit 拉取失败: $PICASSO_ULTRA_COMMIT"
        fi
        if ! git checkout --detach "$PICASSO_ULTRA_COMMIT" >>"$LOG_FILE" 2>&1; then
          die "SukiSU checkout 失败: $PICASSO_ULTRA_COMMIT"
        fi
        ACTUAL=$(git rev-parse HEAD)
        [ "$ACTUAL" = "$PICASSO_ULTRA_COMMIT" ] || die "提交核对失败: 期望 $PICASSO_ULTRA_COMMIT 实际 $ACTUAL"
        ok "SukiSU 实际提交: $ACTUAL"
      fi
"""


def read(p):
    with io.open(p, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write(p, s):
    with io.open(p, "w", encoding="utf-8", newline="") as f:
        f.write(s)


def insert_after_once(path, anchor, add, tag, check, need=1):
    s = read(path)
    if s.count(tag) >= need:
        return "skip (already %d)" % s.count(tag)
    n = s.count(anchor)
    if n != 1:
        return "REFUSE anchor count=%d" % n
    s = s.replace(anchor, anchor + add, 1)
    if not check:
        write(path, s)
    return "ok +%d lines" % add.count("\n")


def main():
    root = sys.argv[1]
    check = "--check" in sys.argv
    yml = os.path.join(root, ".github/workflows/build.yml")
    sh = os.path.join(root, "build.sh")

    print("A dispatch :", insert_after_once(yml, YML_DISPATCH_ANCHOR, YML_DISPATCH_ADD, "picasso_ultra_commit:", check, need=1))
    print("B call     :", insert_after_once(yml, YML_CALL_ANCHOR, YML_CALL_ADD, "picasso_ultra_commit:", check, need=2))
    print("C env      :", insert_after_once(yml, YML_ENV_ANCHOR, YML_ENV_ADD, "PICASSO_ULTRA_COMMIT:", check, need=1))
    print("D build.sh :", insert_after_once(sh, SH_ANCHOR, SH_ADD, "PICASSO_ULTRA_COMMIT", check, need=1))

    if not check:
        y = read(yml)
        h = read(sh)
        assert y.count("picasso_ultra_commit:") == 2, y.count("picasso_ultra_commit:")
        assert y.count("PICASSO_ULTRA_COMMIT:") == 1, y.count("PICASSO_ULTRA_COMMIT:")
        assert h.count("PICASSO_ULTRA_COMMIT") >= 4, h.count("PICASSO_ULTRA_COMMIT")
        print("SELF-CHECK OK")


if __name__ == "__main__":
    main()