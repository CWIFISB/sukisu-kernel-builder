#!/usr/bin/env python3
"""Fail-closed, hash-verified application of the audited picasso SUSFS bundle."""
import hashlib, json, os, subprocess, sys, tarfile, tempfile
from pathlib import Path
D=Path(__file__).resolve().parent
M=json.loads((D/'manifest.json').read_text())
def fail(s):
    raise SystemExit('SUSFS integration refused: '+s)
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def run(cmd):
    r=subprocess.run(cmd,text=True,capture_output=True)
    if r.returncode:
        fail('command failed: '+' '.join(map(str,cmd))+'\n'+r.stdout+r.stderr)
    return r.stdout.strip()
if len(sys.argv)!=3:
    fail('usage: bash integrate_susfs.sh KERNEL_TREE NOVA_TREE')
K=Path(sys.argv[1]).resolve();N=Path(sys.argv[2]).resolve()
if run(['git','-C',str(K),'rev-parse','HEAD'])!=M['kernel_commit']:
    fail('kernel HEAD differs from locked MiCode commit')
if run(['git','-C',str(N),'rev-parse','HEAD'])!=M['nova_commit']:
    fail('Nova HEAD differs from locked builtin commit')
P=D/M['patch_file']
if digest(P)!=M['patch_sha256']:
    fail('bundle patch SHA-256 mismatch')
if not (K/'drivers/kernelsu').exists() or (K/'drivers/kernelsu').resolve()!=(N/'kernel').resolve():
    fail('drivers/kernelsu must resolve to NOVA_TREE/kernel')
abi=(N/'kernel/runtime/ksud.c').read_text()
if 'ksu_handle_sys_read(unsigned int fd, char __user **buf_ptr, size_t *count_ptr)' not in abi:
    fail('Nova sys_read three-argument ABI mismatch')
if 'int ksu_handle_setresuid(uid_t ruid, uid_t euid, uid_t suid)' not in (N/'kernel/hook/lsm_hook.c').read_text():
    fail('Nova setresuid ABI mismatch')
files=M['files']
for e in files:
    rel=Path(e['path'])
    if rel.is_absolute() or '..' in rel.parts:
        fail('unsafe manifest path')
after=all((K/e['path']).is_file() and digest(K/e['path'])==e['after_sha256'] for e in files)
if after:
    print(json.dumps({'susfs':M['susfs_version'],'already_applied':True,'verified_files':len(files)}));sys.exit(0)
for e in files:
    p=K/e['path']
    if e['before_sha256'] is None:
        if p.exists(): fail('new SUSFS file already exists: '+e['path'])
    elif not p.is_file() or digest(p)!=e['before_sha256']:
        fail('kernel source differs before patch: '+e['path'])
base=['patch','--batch','--forward','--fuzz=0','-p1','-d',str(K),'-i',str(P)]
run(base[:1]+['--dry-run']+base[1:])
# Recovery point is created and validated before touching the kernel.
state=K.parent/('susfs-recovery-'+M['patch_sha256'][:12])
state.mkdir(exist_ok=True)
backup=state/'before.tar.gz'
if backup.exists():
    fail('recovery path already exists; retain it and use a clean CI workspace')
with tarfile.open(backup,'x:gz') as tf:
    for e in files:
        if e['before_sha256'] is not None: tf.add(K/e['path'],arcname=e['path'])
(state/'manifest.json').write_text(json.dumps(M,indent=2)+'\n')
with tarfile.open(backup,'r:gz') as tf:
    for e in files:
        if e['before_sha256'] is not None:
            if hashlib.sha256(tf.extractfile(e['path']).read()).hexdigest()!=e['before_sha256']:
                fail('recovery archive verification failed')
print(json.dumps({'target':str(K),'nova':str(N),'files':len(files),'susfs':M['susfs_version'],'patch_sha256':M['patch_sha256'],'recovery':str(state)}),flush=True)
run(base)
for e in files:
    p=K/e['path']
    if not p.is_file() or digest(p)!=e['after_sha256']:
        fail('post-write SHA-256 mismatch: '+e['path'])
read=(K/'fs/read_write.c').read_text();uid=(K/'kernel/sys.c').read_text()
if 'ksu_handle_sys_read(fd, &buf, &count);' not in read or 'if (ksu_handle_setresuid(ruid, euid, suid))' not in uid:
    fail('critical inline hook verification failed')
print(json.dumps({'susfs':M['susfs_version'],'verified_files':len(files),'fuzz':0,'patch_sha256':M['patch_sha256'],'compiled':False}))