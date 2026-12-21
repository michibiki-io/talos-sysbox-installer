#!/usr/bin/env python3
"""Fail-closed public source integration; the lock is the sole source authority."""
import hashlib
import json
import re
import subprocess
import tarfile
import urllib.request
from pathlib import Path

REPOSITORY = 'https://github.com/michibiki-io/sysbox-compat'
CONTRACT = 'proc-sysfs-transfer-v1-thread-pidfd'
BUILD_PROFILE = 'sysbox-compat-v1'
ELF_MACHINES = {'amd64': 62, 'arm64': 183}


def architecture(value):
    if value not in ELF_MACHINES:
        raise ValueError('unsupported architecture: ' + str(value))
    return value


def verify_elf(header, target):
    machine = ELF_MACHINES[architecture(target)]
    if header[:6] != b'\x7fELF\x02\x01' or int.from_bytes(header[18:20], 'little') != machine:
        raise ValueError('executable ABI must be ' + target + ' ELF')

PRODUCTION_PATHS = {
    'sysbox-fs': 'lib/containers/sysbox-fs/sysbox-fs',
    'proc-mount-helper': 'lib/containers/sysbox-fs/proc-mount-helper',
    'sysfs-mount-helper': 'lib/containers/sysbox-fs/sysfs-mount-helper',
    'sysbox-runc': 'bin/sysbox-runc',
}
PRODUCTION_BINARIES = tuple(PRODUCTION_PATHS)
VALIDATION_ONLY = ('helper-checkpoint', 'checkpoint-requester', 'sysfs-checkpoint',
                   'checkpoint-sysfs', 'sysfs-failure-helper', 'thread-sysfs',
                   'launcher.py', 'runtime_exec.py', 'probe_idle.py', 'sysfs_runtime.py',
                   'sysfs-failures.py', 'sysfs-dentry-protection.py', 'sysfs_oracle.py',
                   'test_sysfs_oracle.py')
COMPONENTS = {'root': 'sysbox', 'fs': 'sysbox-fs', 'runc': 'sysbox-runc',
              'ipc': 'sysbox-ipc', 'libs': 'sysbox-libs', 'fuse': 'sysbox-fs/bazil'}
GENERATOR_NAMES = {'protoc-gen-go', 'protoc-gen-go-grpc'}
PATCHES = ('proc-transfer.patch', 'sysfs-transfer.patch',
           'fuse-overlay-mount.patch', 'cilium-bpf-lab.patch')
PRODUCTION_INPUTS = {'helper/proc-mount-helper.c', 'helper/sysfs-mount-helper.c',
                     'helper/fuse-mount-lookup.h', *('patches/' + name for name in PATCHES)}
# The separately packaged warning Agent is not part of the standard Sysbox build.
OPTIONAL_LAB_INPUTS = {'patches/cilium-v1.20.4-warning-lab.patch', 'scripts/build-cilium-lab.py'}
REQUIRED = {'build/sources.lock.json', 'helper/proc-mount-helper.c',
            'patches/proc-transfer.patch', 'LICENSE', 'LICENSES/Apache-2.0.txt',
            'THIRD_PARTY_NOTICES.md', 'tests/upstream/proc_policy_test.go',
            'tests/static/test_lifecycle.py', 'tests/static/test_proc_verifier.py',
            'tests/unit/proc-verifier.c', 'tests/unit/lifecycle.c',
            'tests/unit/helper-checkpoint.c', 'tests/unit/helper-liveness.c',
            'tests/runtime/verify.sh', 'tests/runtime/verify.c',
            'tests/runtime/thread-proc.c', 'tests/runtime/verify-sys.py',
            'tests/runtime/helper-rejections.py', 'tests/runtime/checkpoints.py',
            'tests/runtime/checkpoint-requester.c', 'tests/runtime/stress-proc.py'}
REQUIRED |= PRODUCTION_INPUTS | {
    'LICENSES/bazil-fuse.txt',
    'tests/runtime/checkpoint-sysfs.c',
    'tests/runtime/sysfs-dentry-protection.py',
    'tests/runtime/sysfs-failures.py',
    'tests/runtime/sysfs-interleave.py',
    'tests/runtime/sysfs-network.py',
    'tests/runtime/sysfs-write-policy.py',
    'tests/runtime/sysfs_oracle.py',
    'tests/runtime/thread-sysfs.c',
    'tests/static/test_contracts.py',
    'tests/static/test_sysfs.py',
    'tests/static/test_sysfs_oracle.py',
    'tests/unit/sysfs-checkpoint.c',
    'tests/unit/sysfs-failure-helper.c',
    'tests/unit/sysfs-liveness.c',
    'tests/upstream/fuse_container_test.go',
    'tests/upstream/fuse_identity_test.go',
    'tests/upstream/fuse_mount_target_test.go',
    'tests/upstream/mount_propagation_test.go',
    'tests/upstream/sysfs_dentry_test.go',
    'tests/upstream/sysfs_metadata_test.go',
    'tests/upstream/sysfs_policy_test.go',
    'tests/upstream/sysfs_snapshot_test.go',
}

SYSFS_PATCH_PATHS = {
    'sysbox-fs/bazil/fs/serve.go',
    'sysbox-fs/domain/sysfs.go',
    'sysbox-fs/fuse/dir.go',
    'sysbox-fs/fuse/file.go',
    'sysbox-fs/fuse/server.go',
    'sysbox-fs/fuse/service.go',
    'sysbox-fs/handler/implementations/passThrough.go',
    'sysbox-fs/handler/implementations/sysDevicesVirtual.go',
    'sysbox-fs/handler/implementations/sysfsNetwork.go',
    'sysbox-fs/mount/infoParser.go',
    'sysbox-fs/mount/service.go',
    'sysbox-fs/seccomp/mount.go',
    'sysbox-fs/seccomp/sysfs_transfer.go',
    'sysbox-fs/state/container.go',
    'sysbox-fs/state/containerDB.go',
    'sysbox-fs/sysfstransfer/transfer.go',
}

STANDARD_PATCH_PATHS = {
    'fuse-overlay-mount.patch': {
        'sysbox-fs/handler/implementations/procSysFs.go',
        'sysbox-fs/seccomp/fuse_target.go',
        'sysbox-fs/seccomp/mount.go',
        'sysbox-fs/seccomp/proc_transfer.go',
        'sysbox-fs/seccomp/sysfs_transfer.go',
        'sysbox-fs/seccomp/tracer.go',
        'sysbox-fs/sysfstransfer/transfer.go',
    },
    'cilium-bpf-lab.patch': {
        'sysbox-fs/seccomp/cilium_jit_info.go',
        'sysbox-fs/seccomp/cilium_jit_info_test.go',
        'sysbox-fs/seccomp/perf_output.go',
        'sysbox-fs/seccomp/perf_output_test.go',
        'sysbox-fs/seccomp/tracer.go',
        'sysbox-runc/libsysbox/syscont/cilium_notification_test.go',
        'sysbox-runc/libsysbox/syscont/syscalls.go',
    },
}


def verify_input_scope(files):
    candidates = {name for name in files if name.startswith(('helper/', 'patches/'))}
    if candidates - OPTIONAL_LAB_INPUTS != PRODUCTION_INPUTS:
        raise ValueError('unsupported production input inventory')


def verify_standard_patch(path, expected):
    # Validate both sides, including a removal's old path. The reviewed inputs
    # are ordinary unified diffs with one file pair per Git diff section.
    text = path.read_text()
    sections = re.split(r'^diff --git ', text, flags=re.M)
    if sections[0].strip():
        raise ValueError('unsupported standard patch scope: ' + path.name)
    seen = set()
    for section in sections[1:]:
        match = re.match(r'a/(\S+) b/(\S+)\n', section)
        headers = [re.fullmatch(r'(---|\+\+\+) (\S+)[ \t]*', line)
                   for line in section.splitlines() if line.startswith(('--- ', '+++ '))]
        if (not match or match[1] != match[2] or match[1] in seen or
                len(headers) != 2 or any(header is None for header in headers)):
            raise ValueError('unsupported standard patch scope: ' + path.name)
        name = match[1]
        old, new = (header.groups() for header in headers)
        if (old not in (('---', 'a/' + name), ('---', '/dev/null')) or
                new not in (('+++', 'b/' + name), ('+++', '/dev/null')) or old[1] == new[1]):
            raise ValueError('unsupported standard patch scope: ' + path.name)
        seen.add(name)
    if seen != expected:
        raise ValueError('unsupported standard patch scope: ' + path.name)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def archive_url(revision):
    if not re.fullmatch('[0-9a-f]{40}', revision):
        raise ValueError('integration revision must be a full immutable commit')
    return REPOSITORY.replace('https://github.com/', 'https://codeload.github.com/') + '/tar.gz/' + revision


def load_lock(path):
    lock = json.loads(path.read_text())
    if set(lock) != {'schema_version', 'contract', 'repository', 'revision', 'url', 'sha256', 'input_sha256'}:
        raise ValueError('unsupported integration lock fields')
    if type(lock['schema_version']) is not int or lock['schema_version'] != 1 or lock['contract'] != CONTRACT or lock['repository'] != REPOSITORY:
        raise ValueError('unsupported proc-transfer contract/repository')
    if lock['url'] != archive_url(lock['revision']):
        raise ValueError('integration archive URL does not match immutable revision')
    if not REQUIRED <= set(lock['input_sha256']):
        raise ValueError('missing required integration input')
    verify_input_scope(lock['input_sha256'])
    for name, digest in [('archive', lock['sha256']), *lock['input_sha256'].items()]:
        if not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('invalid input digest: ' + name)
        relative = Path(name)
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('unsafe integration input path')
    return lock


def unpack(archive, destination):
    """Accept only normal public archive files; no links, traversal or duplicates."""
    destination.mkdir(parents=True, exist_ok=False)
    with tarfile.open(archive) as tf:
        prefix = None
        seen = set()
        for member in tf:
            parts = Path(member.name).parts
            if not parts or Path(member.name).is_absolute() or '..' in parts:
                raise ValueError('unsafe integration archive path')
            if prefix is None:
                prefix = parts[0]
            if parts[0] != prefix:
                raise ValueError('multiple archive roots')
            if len(parts) == 1 and member.isdir():
                continue
            if not (member.isfile() or member.isdir()) or len(parts) < 2:
                raise ValueError('unsupported integration archive member')
            name = str(Path(*parts[1:]))
            if name in seen:
                raise ValueError('duplicate integration archive member')
            seen.add(name)
            path = destination / name
            if member.isdir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(tf.extractfile(member).read())
                path.chmod(0o755 if member.mode & 0o111 else 0o644)


def inventory(root):
    return {str(p.relative_to(root)): sha256(p) for p in sorted(root.rglob('*')) if p.is_file()}


def verify_manifest(root, versions):
    manifest = json.loads((root / 'build/sources.lock.json').read_text())
    if set(manifest) != {'schema_version', 'upstream_tag', 'components', 'builder', 'generators', 'source_sha256'}:
        raise ValueError('unsupported upstream manifest fields')
    generators = versions['protobuf_generators']
    if (set(generators) != GENERATOR_NAMES or manifest['generators'] != generators
            or manifest['builder'] != 'golang:1.27.2-trixie@sha256:47667934874913a449b96faa7ef4777fa285d9ec29126ee80ed61c45b7cccf0e'):
        raise ValueError('unsupported upstream build contract; review adapter before updating')
    if type(manifest['schema_version']) is not int or manifest['schema_version'] != 2 or manifest['upstream_tag'] != 'v' + versions['sysbox'] or set(manifest['components']) != set(COMPONENTS):
        raise ValueError('unsupported upstream source manifest')
    for name, component in COMPONENTS.items():
        spec = manifest['components'][name]
        downstream = versions['sources']['sysbox'] if name == 'root' else versions['sysbox_components'][component]
        repository = 'fuse' if name == 'fuse' else component
        if spec != {'repository': 'https://github.com/nestybox/' + repository + '.git', 'revision': downstream['commit']}:
            raise ValueError('Sysbox component revision/repository mismatch: ' + name)
    if not PRODUCTION_INPUTS <= set(manifest['source_sha256']):
        raise ValueError('upstream manifest lacks production input hashes')
    files = inventory(root)
    verify_input_scope(files)
    verify_input_scope(manifest['source_sha256'])
    for name, digest in manifest['source_sha256'].items():
        if name not in PRODUCTION_INPUTS | OPTIONAL_LAB_INPUTS and not name.startswith(('tests/', 'docs/')):
            raise ValueError('unsupported production input: ' + name)
        if not re.fullmatch('[0-9a-f]{64}', digest) or name not in files or files[name] != digest:
            raise ValueError('upstream source manifest hash mismatch: ' + name)
    # This adapter supports the reviewed FD/argument ABI only. A new upstream
    # contract requires code review, not just regeneration of checksums.
    helper = (root / 'helper/proc-mount-helper.c').read_text()
    patch = (root / 'patches/proc-transfer.patch').read_text()
    for required in ('10 requester thread pidfd', 'trusted parent-user launcher', 'supported proc flags'):
        if required not in helper:
            raise ValueError('unsupported helper contract')
    for required in ('const procPidfdThread = 0x80', 'SYSBOX_PROC_TRANSFER_HELPER', 'WithChildReaperGuard', 'NotifIDValid'):
        if required not in patch:
            raise ValueError('unsupported patch contract')
    changed = re.findall(r'^\+\+\+ b/(.+)$', patch, re.M)
    allowed = {'sysbox-fs/nsenter/event.go', 'sysbox-fs/nsenter/eventService.go',
               'sysbox-fs/seccomp/mount.go', 'sysbox-fs/seccomp/proc_transfer.go',
               'sysbox-fs/seccomp/tracer.go', 'sysbox-runc/libcontainer/nsenter/nsexec.c'}
    if set(changed) != allowed:
        raise ValueError('unsupported patch scope')
    sysfs = (root / 'patches/sysfs-transfer.patch').read_text()
    if set(re.findall(r'^\+\+\+ b/(.+)$', sysfs, re.M)) != SYSFS_PATCH_PATHS:
        raise ValueError('unsupported sysfs patch scope')
    for required in ('SYSBOX_SYSFS_TRANSFER_HELPER', 'CaptureSysfsPolicy', 'WithChildReaperGuard'):
        if required not in sysfs:
            raise ValueError('unsupported sysfs patch contract')
    helper = (root / 'helper/sysfs-mount-helper.c').read_text()
    for required in ('sysfs-transfer:', '7 requester Network', '10 requester thread pidfd', '200/201', 'supported sysfs flags', '/tmp'):
        if required not in helper:
            raise ValueError('unsupported sysfs helper contract')
    for name, paths in STANDARD_PATCH_PATHS.items():
        verify_standard_patch(root / 'patches' / name, paths)
    return manifest


def verify_production_inputs(root, baseline):
    """Candidate updates may refresh tests, never silently change production."""
    for name in sorted(PRODUCTION_INPUTS):
        if sha256(root / name) != baseline['input_sha256'][name]:
            raise ValueError('candidate changes reviewed production input: ' + name)


def fetch(lock, archive, root, versions):
    data = urllib.request.urlopen(lock['url'], timeout=120).read()
    if hashlib.sha256(data).hexdigest() != lock['sha256']:
        raise ValueError('integration archive checksum mismatch')
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(data)
    unpack(archive, root)
    if inventory(root) != lock['input_sha256']:
        raise ValueError('integration file inventory/hash mismatch')
    return verify_manifest(root, versions)


def apply_patch(root, integration):
    for name in PATCHES:
        patch = integration / 'patches' / name
        args = ['patch', '--batch', '--forward', '--fuzz=0', '-p1', '-i', str(patch)]
        subprocess.run([*args, '--dry-run'], cwd=root, check=True)
        subprocess.run(args, cwd=root, check=True)


def go_test_outcomes(output, expected):
    states = {'PASS': 'passed', 'FAIL': 'failed', 'SKIP': 'skipped'}
    outcomes = dict.fromkeys(expected, 'not-selected')
    for status, name in re.findall(r'^--- (PASS|FAIL|SKIP): (\S+) \(', output, re.M):
        if name in outcomes:
            outcomes[name] = states[status]
    return outcomes


def verify_pair(local, binaries, target='amd64'):
    """Validate the actual backend payload, ownership and static matched ELFs."""
    for name, relative in PRODUCTION_PATHS.items():
        path = local / relative
        if not path.is_file() or path.is_symlink() or sha256(path) != binaries[name]:
            raise ValueError('missing/mismatched production payload: ' + name)
        stat = path.stat()
        if stat.st_uid != 0 or stat.st_gid != 0 or stat.st_mode & 0o777 != 0o755:
            raise ValueError('production payload must be root-owned mode 0755')
        header = path.read_bytes()[:20]
        verify_elf(header, target)
        program = subprocess.check_output(['readelf', '-l', str(path)], text=True)
        dynamic = subprocess.check_output(['readelf', '-d', str(path)], text=True)
        if 'INTERP' in program or '(NEEDED)' in dynamic:
            raise ValueError('production payload must be static')
    for forbidden in VALIDATION_ONLY:
        if list(local.rglob(forbidden)):
            raise ValueError('validation artifact in production rootfs')


def verify_extension_archive(archive, metadata):
    """Assert final OCI-layer ownership, installed hashes and validation exclusion."""
    if metadata['sysbox_compat'].get('build_profile') != BUILD_PROFILE:
        raise ValueError('production build profile mismatch')
    outputs = metadata['sysbox_compat']['output_sha256']
    if set(outputs) != set(PRODUCTION_BINARIES) or any(outputs[name] != metadata['binary_sha256'][name] for name in outputs):
        raise ValueError('production output inventory mismatch')
    expected = {
        'rootfs/usr/local/bin/sysbox-fs': metadata['binary_sha256']['sysbox-fs'],
        **{'rootfs/usr/local/' + path: outputs[name] for name, path in PRODUCTION_PATHS.items()},
        'rootfs/usr/local/lib/containers/sysbox-fs/supervisor': metadata['supervisor_sha256'],
    }
    runc_path = 'rootfs/usr/local/' + PRODUCTION_PATHS['sysbox-runc']
    files = {}
    links = {}
    runc_verified = False
    with tarfile.open(archive) as outer:
        entry, = json.load(outer.extractfile('manifest.json'))
        target = architecture(metadata.get('inputs', {}).get('architecture', 'amd64'))
        config = json.load(outer.extractfile(entry['Config']))
        if config.get('architecture') != target or config.get('os') != 'linux':
            raise ValueError('extension image architecture differs from build inputs')
        for layer in entry['Layers']:
            with tarfile.open(fileobj=outer.extractfile(layer)) as tf:
                for member in tf:
                    name = member.name.removeprefix('./')
                    if Path(name).name.startswith('.wh.'):
                        raise ValueError('unexpected whiteout in scratch extension image')
                    if name.startswith('rootfs/') and Path(name).name in VALIDATION_ONLY:
                        raise ValueError('test-only artifact in extension image')
                    if name in expected:
                        if member.uid != 0 or member.gid != 0 or member.mode != 0o755:
                            raise ValueError('incorrect image payload ownership/mode')
                        if member.isfile():
                            payload = tf.extractfile(member).read()
                            if name == runc_path:
                                verify_elf(payload[:20], target)
                                runc_verified = True
                            files[name] = hashlib.sha256(payload).hexdigest()
                        elif member.islnk():
                            links[name] = member.linkname.removeprefix('./')
                        else:
                            raise ValueError('image payload must be regular executable')
        for name, target in links.items():
            if target not in files:
                raise ValueError('unresolved image payload hardlink')
            files[name] = files[target]
    if files != expected or not runc_verified or runc_path in links:
        raise ValueError('extension image does not contain the matched production payload')
    return {'build_profile': BUILD_PROFILE, 'production_sha256': metadata['sysbox_compat']['output_sha256'], 'root_owned_mode_0755': True,
            'test_helpers_absent': True}
