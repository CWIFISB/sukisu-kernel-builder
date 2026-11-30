#!/usr/bin/env bash
# Redmi K30i/picasso: factory configuration + pinned Nova + audited SUSFS.
# Never call the repository's generic build.sh; never flash a device.
set -Eeuo pipefail
umask 022
BUNDLE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${PICASSO_WORK:-${RUNNER_TEMP:-/tmp}/picasso-nova-susfs-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}}"
OUTPUT="${PICASSO_OUTPUT:-${GITHUB_WORKSPACE:-$PWD}/output/picasso-nova-susfs}"
KERNEL_COMMIT=61e4abf674639d96a710cd9de44e68ec26eb09dd
NOVA_COMMIT=4bec532dd447e2852aa8932afa768255350c103a
CLANG_COMMIT=252aba16f513a857bc923172f67b0e55e23de35f
GCC64_COMMIT=84fb09fafc92a3d9b4d160f049d46c3c784cc941
GCC32_COMMIT=5a8beef7b1aa2c8ca0dfe4a00358559d12dfa3b6
FACTORY_SHA=a3d52a3759f1f1eee2c55f932d0d6d371355af919e33d610ef4c08723d84a1ea
KERNEL="$WORK/kernel"
NOVA="$KERNEL/KernelSU"
TOOLS="$WORK/tools"
OUT="$KERNEL/out"
JOBS="${JOBS:-$(nproc)}"
# Fail closed rather than overwrite a previous work tree or output.
[[ ! -e "$WORK" && ! -e "$OUTPUT" ]] || { echo 'Work/output already exists; choose new PICASSO_WORK/PICASSO_OUTPUT.' >&2; exit 2; }
mkdir -p "$WORK" "$OUTPUT" "$TOOLS"
exec > >(tee "$OUTPUT/build.log") 2>&1
finish() {
  rc=$?
  trap - EXIT
  set +e
  for f in .config Module.symvers include/config/kernel.release; do
    [[ ! -f "$OUT/$f" ]] || cp "$OUT/$f" "$OUTPUT/$(basename "$f")"
  done
  [[ ! -d "$KERNEL/.git" ]] || git -C "$KERNEL" diff --binary > "$OUTPUT/kernel-source.diff"
  [[ ! -d "$NOVA/.git" ]] || git -C "$NOVA" diff --binary > "$OUTPUT/nova-source.diff"
  printf '{"exit_code":%s,"success":%s}\n' "$rc" "$([[ "$rc" = 0 ]] && echo true || echo false)" > "$OUTPUT/status.json"
  (cd "$OUTPUT" && find . -type f ! -name SHA256SUMS ! -name build.log -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS)
  exit "$rc"
}
trap finish EXIT
printf 'Target: Redmi K30i 5G / picasso, Nova+SUSFS, KPM disabled; no device operations.\n'
printf 'Kernel=%s\nNova=%s\nWork=%s\nOutput=%s\n' "$KERNEL_COMMIT" "$NOVA_COMMIT" "$WORK" "$OUTPUT"
for f in factory.config nova-4.19-compat.patch integrate_susfs.sh packaging/repack_custom.py packaging/packaging_reference.json packaging/unpacked/ramdisk packaging/unpacked/dtb; do
  [[ -s "$BUNDLE/$f" ]] || { echo "Missing reviewed input: $BUNDLE/$f" >&2; exit 2; }
done
printf '%s  %s\n' "$FACTORY_SHA" "$BUNDLE/factory.config" | sha256sum -c -
cp "$BUNDLE/factory.config" "$OUTPUT/factory.config"
find "$BUNDLE" -maxdepth 2 -type f -print0 | sort -z | xargs -0 sha256sum > "$OUTPUT/input-SHA256SUMS"
# All archive URLs use immutable AOSP commits. Record the received archive hashes.
fetch_archive() {
  local name="$1" url="$2" destination="$3"
  mkdir -p "$destination"
  curl --fail --location --retry 3 --connect-timeout 30 --max-time 1800 "$url" -o "$TOOLS/$name.tar.gz"
  sha256sum "$TOOLS/$name.tar.gz" | tee -a "$OUTPUT/toolchain-archives.sha256"
  tar -xzf "$TOOLS/$name.tar.gz" -C "$destination"
}
fetch_archive clang "https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86/+archive/$CLANG_COMMIT/clang-r377782d.tar.gz" "$TOOLS/clang"
fetch_archive gcc64 "https://android.googlesource.com/platform/prebuilts/gcc/linux-x86/aarch64/aarch64-linux-android-4.9/+archive/$GCC64_COMMIT.tar.gz" "$TOOLS/gcc64"
fetch_archive gcc32 "https://android.googlesource.com/platform/prebuilts/gcc/linux-x86/arm/arm-linux-androideabi-4.9/+archive/$GCC32_COMMIT.tar.gz" "$TOOLS/gcc32"
grep -qx '10.0.6' "$TOOLS/clang/AndroidVersion.txt"
export PATH="$TOOLS/clang/bin:$TOOLS/gcc64/bin:$TOOLS/gcc32/bin:$PATH"
{
  cat "$TOOLS/clang/AndroidVersion.txt"
  clang --version
  "$TOOLS/gcc64/bin/aarch64-linux-android-gcc" --version
  "$TOOLS/gcc32/bin/arm-linux-androideabi-gcc" --version
  gcc --version
  uname -a
} | tee "$OUTPUT/toolchain.txt"
checkout_commit() {
  local url="$1" commit="$2" destination="$3"
  git init "$destination"
  git -C "$destination" remote add origin "$url"
  git -C "$destination" fetch --depth 1 origin "$commit"
  git -C "$destination" checkout --detach FETCH_HEAD
  [[ "$(git -C "$destination" rev-parse HEAD)" = "$commit" ]]
}
checkout_commit https://github.com/MiCode/Xiaomi_Kernel_OpenSource.git "$KERNEL_COMMIT" "$KERNEL"
checkout_commit https://github.com/SukiSU-Nova/SukiSU-Nova.git "$NOVA_COMMIT" "$NOVA"
# Same three integration points used by Nova setup.sh and successful run #5.
ln -s ../KernelSU/kernel "$KERNEL/drivers/kernelsu"
printf '\nobj-$(CONFIG_KSU) += kernelsu/\n' >> "$KERNEL/drivers/Makefile"
printf '\nsource "drivers/kernelsu/Kconfig"\n' >> "$KERNEL/drivers/Kconfig"
# Strict patch only guards the unavailable >=5.10 header; no broad source edits.
patch --batch --fuzz=0 --dry-run -p1 -d "$NOVA" < "$BUNDLE/nova-4.19-compat.patch"
patch --batch --fuzz=0 -p1 -d "$NOVA" < "$BUNDLE/nova-4.19-compat.patch"
# Supplied by the independent SUSFS audit. Missing/failed integration is fatal.
bash "$BUNDLE/integrate_susfs.sh" "$KERNEL" "$NOVA"
[[ -s "$KERNEL/fs/susfs.c" && -s "$KERNEL/include/linux/susfs.h" ]]
mkdir -p "$OUT"
cp "$BUNDLE/factory.config" "$OUT/.config"
# factory already enables SELinux/AUDIT/NET/KALLSYMS. Add only requested features.
"$KERNEL/scripts/config" --file "$OUT/.config" -e KSU -e KSU_SUSFS -d KPM
cp "$OUT/.config" "$OUTPUT/requested.config"
MAKE=(make -C "$KERNEL" O="$OUT" ARCH=arm64 CC="$TOOLS/clang/bin/clang" CLANG_TRIPLE=aarch64-linux-gnu- CROSS_COMPILE="$TOOLS/gcc64/bin/aarch64-linux-android-" CROSS_COMPILE_ARM32="$TOOLS/gcc32/bin/arm-linux-androideabi-" CROSS_COMPILE_COMPAT="$TOOLS/gcc32/bin/arm-linux-androideabi-" LD="$TOOLS/gcc64/bin/aarch64-linux-android-ld" HOSTCFLAGS=-fcommon)
"${MAKE[@]}" olddefconfig
python3 - "$BUNDLE/factory.config" "$OUT/.config" "$OUTPUT/config-diff.json" <<'PY'
import json,pathlib,re,sys

def parse(path):
    values={}
    for line in pathlib.Path(path).read_text().splitlines():
        m=re.fullmatch(r'(CONFIG_[A-Za-z0-9_]+)=(.*)',line)
        if m: values[m[1]]=m[2]
        else:
            m=re.fullmatch(r'# (CONFIG_[A-Za-z0-9_]+) is not set',line)
            if m: values[m[1]]='n'
    return values
before,after=map(parse,sys.argv[1:3])
changes=[{'key':k,'factory':before.get(k),'built':after.get(k)} for k in sorted(before.keys()|after.keys()) if before.get(k)!=after.get(k)]
report={'changes':changes,'change_count':len(changes),'protected':{k:{'factory':before.get(k),'built':after.get(k)} for k in ['CONFIG_LOCALVERSION','CONFIG_LOCALVERSION_AUTO','CONFIG_MODVERSIONS']}}
pathlib.Path(sys.argv[3]).write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
for key in report['protected']:
    if before.get(key)!=after.get(key): raise SystemExit('Protected factory option changed: '+key)
for key in sorted(before):
    if before[key]=='m' and after.get(key)!='m': raise SystemExit('Factory module option changed: '+key)
for key,value in {'CONFIG_KSU':'y','CONFIG_KSU_SUSFS':'y','CONFIG_KPM':'n','CONFIG_MODVERSIONS':'y'}.items():
    if after.get(key)!=value: raise SystemExit('Required final option mismatch: '+key)
print('Configuration verified; differences:',len(changes))
PY
# Only Image; no all/modules/dtb targets and no blanket =m -> =y fallback.
"${MAKE[@]}" -j"$JOBS" Image
[[ -s "$OUT/arch/arm64/boot/Image" && -s "$OUT/Module.symvers" ]]
cp "$OUT/arch/arm64/boot/Image" "$OUTPUT/Image"
cp "$OUT/Module.symvers" "$OUTPUT/Module.symvers"
cp "$OUT/include/config/kernel.release" "$OUTPUT/kernel.release"
python3 "$BUNDLE/packaging/repack_custom.py" --kernel "$OUTPUT/Image" --output "$OUTPUT/boot.img" --reference-dir "$BUNDLE/packaging" --tools-dir "$TOOLS/packaging" --download-tools
[[ -s "$OUTPUT/boot.img" ]]
python3 - "$OUTPUT" "$KERNEL_COMMIT" "$NOVA_COMMIT" "$CLANG_COMMIT" "$GCC64_COMMIT" "$GCC32_COMMIT" <<'PY'
import hashlib,json,pathlib,sys
out=pathlib.Path(sys.argv[1]); files={}
for p in sorted(out.iterdir()):
    if p.is_file() and p.name not in {'build.log','manifest.json','SHA256SUMS'}:
        files[p.name]={'size':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
manifest={'device':'picasso','model':'Redmi K30i 5G','kernel_commit':sys.argv[2],'nova_commit':sys.argv[3],'clang_commit':sys.argv[4],'clang_version':'10.0.6','gcc64_commit':sys.argv[5],'gcc32_commit':sys.argv[6],'SUSFS':True,'KPM':False,'files':files,'runtime_boot_tested':False}
(out/'build-manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n')
PY
printf 'Completed Nova+SUSFS boot.img; not flashed or runtime-tested.\n'
