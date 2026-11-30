#!/usr/bin/env python3
"""Build a new EXPERIMENTAL boot.img using pinned AOSP tools and stock components.
No device access. Requires no original 128 MiB boot.img in CI. Never overwrites.
"""
import argparse
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request

BASE = Path(__file__).resolve().parent


def fail(message):
    raise RuntimeError(message)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()

def checked_file(path, expected_hash, expected_bytes=None):
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        fail('Not a regular file: ' + str(path))
    if expected_bytes is not None and path.stat().st_size != expected_bytes:
        fail('Size mismatch: ' + str(path))
    if sha256(path) != expected_hash:
        fail('SHA-256 mismatch: ' + str(path))
    return path


def official_tools(ref, root, allow_download):
    root = Path(root).resolve()
    results = {}
    for key, entry in ref['tools'].items():
        dest = root / entry['path']
        if not dest.exists():
            if not allow_download:
                fail('Missing tool; use --download-tools to fetch pinned official sources: ' + str(dest))
            url = entry['url']
            if not url.startswith('https://android.googlesource.com/') or entry['commit'] not in url:
                fail('Only exact-commit official AOSP tool sources allowed')
            req = urllib.request.Request(url, headers={'User-Agent': 'picasso-experimental-repack/1.0'})
            with urllib.request.urlopen(req, timeout=60) as response:
                content = base64.b64decode(response.read(), validate=False)
            if len(content) != entry['bytes'] or hashlib.sha256(content).hexdigest() != entry['sha256']:
                fail('Downloaded tool failed pinned content check: ' + key)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as f:
                f.write(content)
        results[key] = checked_file(dest, entry['sha256'], entry['bytes'])
    return results


def load_avb(path):
    spec = importlib.util.spec_from_file_location('pinned_aosp_avbtool', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', required=True, type=Path, help='New uncompressed ARM64 Image, not boot.img')
    parser.add_argument('--output', required=True, type=Path, help='New path ending /boot.img; existing targets refused')
    parser.add_argument('--reference-dir', type=Path, default=BASE, help='Contains packaging_reference.json and unpacked/{ramdisk,dtb}')
    parser.add_argument('--tools-dir', type=Path, default=None, help='Tool cache root; defaults to reference-dir/official')
    parser.add_argument('--download-tools', action='store_true', help='Explicitly fetch only missing pinned AOSP files')
    args = parser.parse_args()
    reference_dir = args.reference_dir.resolve(strict=True)
    reference_path = reference_dir / 'packaging_reference.json'
    ref = json.loads(reference_path.read_text(encoding='utf-8'))
    if ref.get('schema_version') != 1:
        fail('Unsupported packaging reference schema')
    cfg = ref['avb']
    if cfg['partition_name'] != 'boot' or cfg['algorithm'] != 'NONE' or cfg['partition_size'] != 134217728:
        fail('Reference must match audited boot/NONE/128MiB packaging')
    kernel = args.kernel.resolve(strict=True)
    if not kernel.is_file():
        fail('Kernel must be a regular file')
    with kernel.open('rb') as f:
        header = f.read(64)
    if header[:8] == b'ANDROID!' or header[56:60] != b'ARMd':
        fail('Input must be uncompressed ARM64 Image, not a boot image or gzip image')
    kernel_hash = sha256(kernel)
    if kernel_hash == ref['source_image']['sha256']:
        fail('Whole reference boot image is not a kernel input')
    output = args.output.expanduser().absolute()
    if output.name != 'boot.img':
        fail('Output basename must be boot.img for official AVB HashDescriptor verification')
    if output.exists() or output.is_symlink():
        fail('Refusing to overwrite existing output: ' + str(output))
    protected = [kernel, reference_path.resolve()]
    old_path = ref['source_image'].get('original_path_for_protection')
    if old_path:
        protected.append(Path(old_path).resolve())
    if output.resolve() in protected:
        fail('Output collides with protected input path')
    manifest_path = output.parent / 'manifest.json'
    if manifest_path.exists() or manifest_path.is_symlink():
        fail('Refusing to overwrite existing manifest: ' + str(manifest_path))
    components = {}
    for name in ('ramdisk', 'dtb'):
        entry = ref['components'][name]
        path = (reference_dir / entry['path']).resolve(strict=True)
        if not path.is_relative_to(reference_dir):
            fail('Component must remain inside reference-dir')
        components[name] = checked_file(path, entry['sha256'], entry['bytes'])
    tools = official_tools(ref, args.tools_dir or reference_dir / 'official', args.download_tools)
    avb = load_avb(tools['avbtool'])
    # Audited args are option/value pairs. Prevent I/O redirection or injected file inputs.
    mkargs = ref['mkbootimg_args']
    allowed = {'--header_version', '--os_version', '--os_patch_level', '--pagesize', '--base', '--kernel_offset', '--ramdisk_offset', '--second_offset', '--tags_offset', '--dtb_offset', '--board', '--cmdline'}
    if len(mkargs) % 2 or any(mkargs[i] not in allowed for i in range(0, len(mkargs), 2)):
        fail('Unexpected mkbootimg argument in packaging reference')
    if dict(zip(mkargs[::2], mkargs[1::2])).get('--header_version') != '2':
        fail('Reference is not boot header v2')
    print(json.dumps({'status': 'EXPERIMENTAL_UNFLASHED', 'target': ref['target'], 'kernel': str(kernel), 'kernel_sha256': kernel_hash, 'output': str(output), 'partition_bytes': cfg['partition_size'], 'preserve_ramdisk_dtb': True}, sort_keys=True), flush=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    logs = []
    with tempfile.TemporaryDirectory(prefix='.repack-', dir=output.parent) as temp:
        stage = Path(temp)
        staged_boot = stage / 'boot.img'
        def run(name, argv):
            cmd = [sys.executable, *map(str, argv)]
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
            log = {'name': name, 'argv': cmd, 'returncode': result.returncode, 'stdout': result.stdout.decode(errors='replace'), 'stderr': result.stderr.decode(errors='replace')}
            logs.append(log)
            if result.returncode:
                fail(name + ' failed: ' + json.dumps(log, ensure_ascii=False))
            return result.stdout
        run('mkbootimg', [tools['mkbootimg'], *mkargs, '--kernel', kernel, '--ramdisk', components['ramdisk'], '--dtb', components['dtb'], '--output', staged_boot])
        raw_body_bytes = staged_boot.stat().st_size
        footer_args = [tools['avbtool'], 'add_hash_footer', '--image', staged_boot, '--partition_size', str(cfg['partition_size']), '--partition_name', cfg['partition_name'], '--hash_algorithm', cfg['hash_algorithm'], '--salt', cfg['salt'], '--algorithm', cfg['algorithm'], '--rollback_index', str(cfg['rollback_index']), '--rollback_index_location', str(cfg['rollback_index_location']), '--flags', str(cfg['flags']), '--internal_release_string', cfg['release_string']]
        for prop in cfg['properties']:
            footer_args += ['--prop', prop['key'] + ':' + prop['value']]
        run('add_hash_footer', footer_args)
        run('verify_image', [tools['avbtool'], 'verify_image', '--image', staged_boot])
        official_info = run('info_image', [tools['avbtool'], 'info_image', '--image', staged_boot]).decode()
        run('unpack_verification', [tools['unpack_bootimg'], '--boot_img', staged_boot, '--out', stage / 'unpacked', '--format', 'info'])
        for name in ('kernel', 'ramdisk', 'dtb'):
            expected_hash = kernel_hash if name == 'kernel' else ref['components'][name]['sha256']
            checked_file(stage / 'unpacked' / name, expected_hash)
        handler = avb.ImageHandler(str(staged_boot), read_only=True)
        footer, vh, descriptors, size = avb.Avb()._parse_image(handler)
        if size != cfg['partition_size'] or footer.original_image_size != raw_body_bytes:
            fail('AVB size/bounds mismatch')
        hds = [d for d in descriptors if isinstance(d, avb.AvbHashDescriptor)]
        if len(hds) != 1 or hds[0].image_size != raw_body_bytes:
            fail('Expected one recomputed boot hash descriptor')
        output_hash = sha256(staged_boot)
        with staged_boot.open('rb') as f:
            f.seek(576)
            boot_id = f.read(32).hex()
        # Check original input components and new kernel remain unchanged after tools ran.
        if sha256(kernel) != kernel_hash:
            fail('Kernel input changed during packaging')
        for name in ('ramdisk', 'dtb'):
            checked_file(components[name], ref['components'][name]['sha256'], ref['components'][name]['bytes'])
        manifest = {'schema_version': 1, 'status': 'EXPERIMENTAL_UNFLASHED', 'device_tested': False, 'warning': ref['warning'], 'target': ref['target'], 'source_reference_sha256': ref['source_image']['sha256'], 'reference_config_sha256': sha256(reference_path), 'kernel': {'path': str(kernel), 'bytes': kernel.stat().st_size, 'sha256': kernel_hash, 'identical_to_factory_kernel': kernel_hash == ref['components']['kernel']['sha256']}, 'components_preserved': {name: {'bytes': ref['components'][name]['bytes'], 'sha256': ref['components'][name]['sha256']} for name in ('ramdisk', 'dtb')}, 'output': {'path': str(output), 'bytes': size, 'sha256': output_hash, 'identical_to_factory_image': output_hash == ref['source_image']['sha256'], 'boot_id_hex': boot_id}, 'avb': {'body_bytes': raw_body_bytes, 'vbmeta_offset': footer.vbmeta_offset, 'vbmeta_size': footer.vbmeta_size, 'algorithm_type': vh.algorithm_type, 'digest': hds[0].digest.hex(), 'official_info': official_info}, 'tools': {key: {'path': str(tools[key]), 'commit': entry['commit'], 'sha256': entry['sha256']} for key, entry in ref['tools'].items()}, 'runtime': {'python': platform.python_version()}, 'verification': {'official_avb_verify': 'PASS', 'reextracted_kernel_sha256': 'PASS', 'ramdisk_sha256': 'PASS', 'dtb_sha256': 'PASS', 'input_immutability': 'PASS'}, 'commands': logs}
        staged_manifest = stage / 'manifest.json'
        staged_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        # Reserve new destinations with O_EXCL, then atomically rename over our own
        # placeholders. No hard links: Android proot may emulate them as .l2s symlinks.
        # If a second reservation fails, release only our verified placeholder.
        reserved = []
        try:
            for destination in (output, manifest_path):
                fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                stat = os.fstat(fd)
                os.close(fd)
                reserved.append((destination, stat.st_dev, stat.st_ino))
        except OSError:
            for destination, device, inode in reserved:
                current = destination.lstat()
                if current.st_dev == device and current.st_ino == inode and current.st_size == 0:
                    destination.unlink()
            raise
        for destination, device, inode in reserved:
            current = destination.lstat()
            if current.st_dev != device or current.st_ino != inode or current.st_size != 0:
                fail('Reserved destination changed during packaging: ' + str(destination))
        os.replace(staged_boot, output)
        os.replace(staged_manifest, manifest_path)

    if sha256(output) != output_hash:
        fail('Published output read-back hash mismatch')
    json.loads(manifest_path.read_text(encoding='utf-8'))
    print(json.dumps({'status': 'EXPERIMENTAL_UNFLASHED', 'output': str(output), 'bytes': output.stat().st_size, 'sha256': output_hash, 'manifest': str(manifest_path), 'official_avb_verify': 'PASS'}, sort_keys=True))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        raise SystemExit(1)
