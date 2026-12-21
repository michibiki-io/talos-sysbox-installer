#!/usr/bin/env python3
"""Assemble helpers only inside the locked builder; never reads host programs."""
import hashlib
import base64
import json
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path
from official_sources import collect, verify_catalogue, is_notice, stable_json, download as download_locked
import sysbox_compat
import ubuntu_sources

LOCK = json.loads(Path('/work/versions.lock.json').read_text())
OUT = Path('/out')
LOCAL = OUT / 'rootfs/usr/local'
SOURCES = OUT / 'sources'
LIC = LOCAL / 'share/licenses/talos-sysbox'
packages = set()
integration_record = {}
FS_TAGS = 'netgo osusergo'
RUNC_TAGS = 'seccomp apparmor idmapped_mnt netgo osusergo'


def run(args):
    return subprocess.check_output(args, text=True).strip()


def download(spec, target):
    download_locked(spec, target)


def owner(path):
    try:
        result = run(['dpkg-query', '-S', str(path)])
    except subprocess.CalledProcessError:
        # dpkg records pre-usrmerge paths for some files.
        alt = str(path).replace('/usr/lib/', '/lib/', 1).replace('/usr/bin/', '/bin/', 1)
        result = run(['dpkg-query', '-S', alt])
    packages.add(result.split(': ')[0])


def copy_file(path, root, destination=None):
    path = Path(path)
    dest = root / (destination or str(path)).lstrip('/')
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path.resolve(), dest)
    owner(path.resolve())


def helper(path, root, destination=None):
    copy_file(path, root, destination)
    result = subprocess.run(['ldd', str(path)], capture_output=True, text=True)
    if 'not found' in result.stdout:
        raise RuntimeError('Unresolved helper library')
    for dependency in re.findall(r'(/[\w./+\-]+)', result.stdout):
        copy_file(dependency, root)


def extract_source(archive, destination):
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as tf:
        members=[]
        for m in tf:
            parts=Path(m.name).parts[1:]
            if not parts: continue
            m.name=str(Path(*parts))
            members.append(m)
        tf.extractall(destination, members=members, filter='data')


def rebuild_sysbox():
    source_root=Path('/work/sysbox-source')
    extract_source(SOURCES/'sysbox.tar.gz', source_root)
    for component,spec in LOCK['sysbox_components'].items():
        archive=SOURCES/(component+'.tar.gz')
        download(spec, archive)
        extract_source(archive, source_root/component)
    # Use the upstream packaging compatibility adjustment, inside this builder
    # only. The exact adjustment is included in the corresponding build source.
    header=Path('/usr/include/linux/seccomp.h')
    text=header.read_text()
    header.write_text(re.sub(r'(#define\s+SECCOMP_IOCTL_NOTIF_ID_VALID\s+)SECCOMP_IOW\(2, __u64\)', r'\1SECCOMP_IOR(2, __u64)', text))
    target=Path('/work/rebuilt');target.mkdir()
    links=source_root/'link-maps';links.mkdir()
    env=dict(os.environ,CGO_ENABLED='1',GOTOOLCHAIN='local',GOFLAGS='-mod=readonly -p=2',GOMAXPROCS='2',GOPROXY='https://proxy.golang.org',GOSUMDB='sum.golang.org',GOPRIVATE='',GONOSUMDB='',GONOPROXY='',PYTHONDONTWRITEBYTECODE='1')
    integration_lock = sysbox_compat.load_lock(Path('/work/project/build/sysbox-compat.lock.json'))
    integration_root = SOURCES / 'sysbox-compat'
    manifest = sysbox_compat.fetch(integration_lock, SOURCES / 'sysbox-compat.tar.gz', integration_root, LOCK)
    # Version-qualified installs verify the generator modules with the Go checksum
    # database. The module sources and notices are retained with the runtime inputs below.
    generator_bin = '/work/protobuf-bin'
    generator_env = dict(env, CGO_ENABLED='0', GOBIN=generator_bin)
    for package in LOCK['protobuf_generators'].values():
        subprocess.run(['go', 'install', '-trimpath', package], env=generator_env, check=True)
    proto_env = dict(env, PATH=generator_bin + ':' + env['PATH'])
    for part in ('sysboxFs','sysboxMgr'):
        proto_dir=source_root/'sysbox-ipc'/(part+'Grpc')/(part+'Protobuf')
        subprocess.run(['protoc', '-I.', '-I/usr/include', part + 'Protobuf.proto',
                        '--go_out=paths=source_relative:.', '--go-grpc_out=paths=source_relative:.'],
                       cwd=proto_dir, env=proto_env, check=True)
        generated=SOURCES/'generated/sysbox-ipc'/(part+'Grpc')/(part+'Protobuf')
        generated.mkdir(parents=True,exist_ok=True)
        for suffix in ('.pb.go', '_grpc.pb.go'):
            shutil.copy2(proto_dir / (part + 'Protobuf' + suffix), generated)
    for notice in ('LICENSE', 'LICENSES/Apache-2.0.txt', 'LICENSES/bazil-fuse.txt', 'THIRD_PARTY_NOTICES.md'):
        dest = LIC / 'sysbox-compat' / notice
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(integration_root / notice, dest)
    integration_record.update({'build_profile': sysbox_compat.BUILD_PROFILE, 'lock': integration_lock, 'upstream_manifest': manifest,
                               'effective_go': run(['go', 'version']),
                               'effective_cc': run(['cc', '--version']).splitlines()[0],
                               'effective_ld': run(['ld', '--version']).splitlines()[0],
                               'effective_protoc': run(['protoc', '--version']),
                               'protobuf_generators': {
                                   name: run([str(Path(generator_bin) / name), '--version'])
                                   for name in LOCK['protobuf_generators']},
                               'standalone_build_scope': 'mgr built before patch application; fs and runc built from the same patched source tree'})
    builds = [('sysbox-mgr', 'idmapped_mnt netgo osusergo', '.'),
              ('sysbox-fs', FS_TAGS, './cmd/sysbox-fs'),
              ('sysbox-runc', RUNC_TAGS, '.')]
    generating = os.environ.get('GENERATE_MODULE_LOCKS') == '1'
    if not generating:
        # The manager reads the local runc module before its standalone build.
        for component, _, _ in builds:
            module_locks = Path('/work/project/build/sysbox-module-locks') / component
            for name in ('go.mod', 'go.sum'):
                shutil.copy2(module_locks / name, source_root / component / name)
    for component, tags, package in builds:
        if component == 'sysbox-fs':  # The manager and its local dependencies have already been built.
            integration_record['unpatched_nsexec_sha256'] = sysbox_compat.sha256(source_root / 'sysbox-runc/libcontainer/nsenter/nsexec.c')
            sysbox_compat.apply_patch(source_root, integration_root)
            integration_record['patched_nsexec_sha256'] = sysbox_compat.sha256(source_root / 'sysbox-runc/libcontainer/nsenter/nsexec.c')
            if integration_record['patched_nsexec_sha256'] == integration_record['unpatched_nsexec_sha256']:
                raise RuntimeError('standard compatibility patches did not change nsexec')
        commit=LOCK['sysbox_components'][component]['commit']
        if component in ('sysbox-fs', 'sysbox-runc'):
            commit += '+sysbox-compat.' + integration_lock['revision'][:12]
            integration_record['embedded_' + component.removeprefix('sysbox-') + '_commit'] = commit
        linkmap=links/(component+'.map')
        flags=f"-buildid= -w -linkmode=external -extldflags '-static -Wl,-Map,{linkmap}' -X 'main.edition=Community Edition (CE)' -X main.version={LOCK['sysbox']} -X main.commitId={commit} -X main.builtAt=locked-source-build -X main.builtBy=michibiki.io"
        build_env=dict(env,GOFLAGS='-mod=mod -p=2') if generating else env
        subprocess.run(['go','build','-buildvcs=false','-trimpath','-tags',tags,'-ldflags',flags,'-o',str(target/component),package],cwd=source_root/component,env=build_env,check=True)
        version_output = run([str(target/component), '--version'])
        fields = dict(re.findall(r'^[ \t]*(version|commit):[ \t]+(\S+)$', version_output, re.M))
        if fields != {'version': LOCK['sysbox'], 'commit': commit}:
            raise RuntimeError(component + ' embedded version or commit mismatch')
        integration_record[component.removeprefix('sysbox-') + '_version'] = version_output
        for name in ('go.mod','go.sum'):
            file=source_root/component/name
            dest=SOURCES/'effective-modules'/component/name
            dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(file,dest)
            if generating:
                print('MODULE_LOCK::'+component+'::'+name+'::'+base64.b64encode(file.read_bytes()).decode(),flush=True)
        # Linker maps identify the actual static archives. Collect their owners'
        # matching signed-snapshot source packages and license texts too.
        for library in set(re.findall(r'(/[^\s()]+\.a)',linkmap.read_text())):
            if Path(library).is_file(): owner(Path(library).resolve())
    for name in ('proc-mount-helper', 'sysfs-mount-helper'):
        helper_map = links / (name + '.map')
        subprocess.run(['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-static',
                        '-Wl,-Map,' + str(helper_map), str(integration_root / ('helper/' + name + '.c')),
                        '-o', str(target / name)], check=True)
        for library in set(re.findall(r'(/[^\s()]+\.a)', helper_map.read_text())):
            if Path(library).is_file(): owner(Path(library).resolve())
    # Preserve linker evidence for actual linked static library attribution.
    shutil.copytree(links, SOURCES / 'link-maps')
    build_validation(integration_root, source_root, env)
    for path in source_root.rglob('*'):
        if path.is_file() and is_notice(str(path)):
            destination=LIC/'sysbox-source'/path.relative_to(source_root)
            destination.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,destination)
    # Retain the exact checksum-verified module archives used by the build.
    module_cache=Path('/root/go/pkg/mod/cache/download')
    if module_cache.exists():
        for path in module_cache.rglob('*'):
            if path.is_file() and path.suffix in ('.zip','.mod','.info') and 'sumdb' not in path.parts:
                relative=path.relative_to(module_cache)
                if (SOURCES/'official/go-modules'/relative).is_file():continue
                destination=SOURCES/'go-modules'/relative
                destination.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,destination)
    for path in Path('/root/go/pkg/mod').rglob('*'):
        if path.is_file() and is_notice(str(path)) and '/cache/' not in str(path):
            destination=LIC/'go-modules'/path.relative_to(Path('/root/go/pkg/mod'))
            destination.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,destination)
    return target



def build_validation(integration, source_root, env):
    """Fixed-source regressions and separate trusted-launcher artifacts."""
    validation = OUT / 'validation'
    validation.mkdir()
    shutil.copytree(integration / 'tests/runtime', validation / 'runtime')
    # Exact upstream oracle tree: retained and inventoried before image export.
    shutil.copytree(integration, validation / 'oracle')
    shutil.copy2('/work/project/build/runtime_launcher.py', validation / 'launcher.py')
    for name in ('runtime_exec.py', 'probe_idle.py', 'sysfs_runtime.py'):
        shutil.copy2('/work/project/build/' + name, validation / name)
    shutil.copy2('/work/ctr', validation / 'ctr')
    for source, output, threaded in [('tests/unit/helper-checkpoint.c', 'helper-checkpoint', False),
                                     ('tests/runtime/checkpoint-requester.c', 'checkpoint-requester', True),
                                     ('tests/unit/sysfs-checkpoint.c', 'sysfs-checkpoint', False),
                                     ('tests/runtime/checkpoint-sysfs.c', 'checkpoint-sysfs', True),
                                     ('tests/runtime/thread-sysfs.c', 'thread-sysfs', True),
                                     ('tests/unit/sysfs-failure-helper.c', 'sysfs-failure-helper', False)]:
        args = ['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-static']
        if threaded: args.append('-pthread')
        if output == 'sysfs-failure-helper':
            args += ['-DTEST_HELPER="/sysfs-mount-helper"',
                     '-DTEST_TRIGGER="/tmp/issue5-failure-switch"']
        subprocess.run([*args, str(integration / source), '-o', str(validation / output)], check=True)
    fs = source_root / 'sysbox-fs'
    for source, destination in (
            ('sysfs_policy_test.go', 'sysfstransfer/policy_test.go'),
            ('sysfs_snapshot_test.go', 'mount/sysfs_snapshot_test.go'),
            ('sysfs_metadata_test.go', 'handler/implementations/sysfs_metadata_test.go'),
            ('sysfs_dentry_test.go', 'fuse/sysfs_dentry_test.go'),
            ('fuse_container_test.go', 'fuse/fuse_container_test.go'),
            ('fuse_identity_test.go', 'bazil/fs/lookup_identity_test.go')):
        shutil.copy2(integration / 'tests/upstream' / source, fs / destination)
    seccomp = source_root / 'sysbox-fs/seccomp'
    for name in ('proc_policy_test.go', 'fuse_mount_target_test.go', 'mount_propagation_test.go'):
        shutil.copy2(integration / 'tests/upstream' / name, seccomp / name)
    (seccomp / 'testdata').mkdir(exist_ok=True)
    shutil.copy2(integration / 'tests/unit/lifecycle.c', seccomp / 'testdata/proc_lifecycle.c')
    checks = [(['go', 'test', '-v', '-tags', FS_TAGS, './seccomp', '-run',
                '^TestProc(PolicyBeforeNestedTransfer|RequesterThreadPidfd|TransferInvalidNotificationDoesNotLaunch|TransferRealNotification)$', '-count=1'], source_root / 'sysbox-fs', 180),
              (['python3', '-m', 'unittest', 'discover', '-s', 'tests/static', '-p', 'test_lifecycle.py', '-v'], integration, 120),
              (['python3', '-m', 'unittest', 'discover', '-s', 'tests/static', '-p', 'test_proc_verifier.py', '-v'], integration, 120)]
    compatibility_checks = [
        (fs, FS_TAGS, './seccomp', (
            'TestRetryMountPropagationInKernel', 'TestFuseRequesterDescriptor',
            'TestFuseRequesterFilesystemIDs', 'TestFuseTargetKeepsSelectedDescriptor',
            'TestFuseOverlayMountAncestry', 'TestFuseBindAtimeOperation', 'TestFuseWorkerReplyDeadline',
            'TestFuseWorkerSlots', 'TestFuseWorkerProcess', 'TestFuseLegacyMountFlags')),
        (fs, FS_TAGS, './seccomp', (
            'TestPerfOutputScope', 'TestPerfOutputAttrs', 'TestPerfOutputCgroupTarget',
            'TestPerfOutputContinuesAfterRegistrationRemoval', 'TestCiliumCompatABIFallsBack',
            'TestCiliumJITProbeRequest', 'TestCiliumJITProbeReply')),
        (source_root / 'sysbox-runc', RUNC_TAGS, './libsysbox/syscont', ('TestCiliumNotificationsByDefault',)),
    ]
    expected = {}
    for cwd, tags, package, names in compatibility_checks:
        command = ['go', 'test', '-v', '-tags', tags, package, '-run', '^(' + '|'.join(names) + ')$', '-count=1']
        checks.append((command, cwd, 180))
        expected[tuple(command)] = names
    checks += [(['go', 'test', '-v', './sysfstransfer', '-count=1'], fs, 180),
               (['go', 'test', '-v', './mount', '-run', '^TestSysfsRegistration(Snapshot|RootMetadata)$', '-count=1'], fs, 180)]
    # External upstream mocks are obsolete. Compile every production file with
    # only the selected immutable regressions, as the upstream recipe specifies.
    for directory, fixtures, selection in (
            ('handler/implementations', ['sysfs_metadata_test.go'], '^TestNetwork(SourceMetadata|MetadataGrandchild)$'),
            ('fuse', ['sysfs_dentry_test.go', 'fuse_container_test.go'], '^Test(ProtectedNetworkLookupFailure|NetworkOwningContainer)$'),
            ('bazil/fs', ['lookup_identity_test.go'], '^Test(LookupIdentityFreshAttributes|GetattrDispatchInode|NetworkReadDirDispatch)$')):
        # Use the production fs module graph for local bazil as well.
        cwd = fs
        relative = directory
        sources = [str(path.relative_to(cwd)) for path in sorted((cwd / relative).glob('*.go')) if not path.name.endswith('_test.go')]
        sources += [relative + '/' + name for name in fixtures]
        checks.append((['go', 'test', '-v', *sources, '-run', selection, '-count=1'], cwd, 180))
    for name in ('test_sysfs.py', 'test_sysfs_oracle.py', 'test_contracts.py'):
        # Packaging contracts that require upstream git inventory are not selected.
        selection = (['tests.static.test_contracts.Contracts.test_baseline_and_build_pins',
                      'tests.static.test_contracts.Contracts.test_script_syntax'] if name == 'test_contracts.py'
                     else ['discover', '-s', 'tests/static', '-p', name])
        checks.append((['python3', '-m', 'unittest', *selection, '-v'], integration, 120))
    rejection = subprocess.run(['/work/rebuilt/proc-mount-helper', '0', '0', '0'],
                               close_fds=True, capture_output=True, timeout=5)
    if rejection.returncode == 0 or b'proc-transfer:' not in rejection.stderr:
        raise RuntimeError('production helper accepted an unauthorized direct launch')
    results = [{'command': ['proc-mount-helper', '0', '0', '0'], 'status': 'passed', 'conditional_skips': 0}]
    sysfs_rejection = subprocess.run(['/work/rebuilt/sysfs-mount-helper', '0', '0', '0'], close_fds=True, capture_output=True, timeout=5)
    if sysfs_rejection.returncode == 0 or b'sysfs-transfer:' not in sysfs_rejection.stderr:
        raise RuntimeError('production sysfs helper accepted an unauthorized direct launch')
    results.append({'command': ['sysfs-mount-helper', '0', '0', '0'], 'status': 'passed', 'conditional_skips': 0})
    for command, cwd, timeout in checks:
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
        evidence = {'command': command, 'status': 'passed' if result.returncode == 0 else 'failed',
                    'conditional_skips': result.stdout.count('--- SKIP:') + result.stderr.count('skipped')}
        if names := expected.get(tuple(command)):
            evidence['tests'] = sysbox_compat.go_test_outcomes(result.stdout, names)
            if any(status != 'passed' for status in evidence['tests'].values()):
                evidence['status'] = 'failed'
        results.append(evidence)
        (validation / 'upstream-results.json').write_text(stable_json(results))
        if evidence['status'] == 'failed':
            print(result.stdout, result.stderr, flush=True)
            raise RuntimeError('selected upstream regression failed')
    record = {'schema_version': 1, 'revision': integration_record['lock']['revision'],
              'build_profile': sysbox_compat.BUILD_PROFILE, 'architecture': LOCK['architecture'], 'launcher_python_minimum': '3.12', 'contract': sysbox_compat.CONTRACT,
              'source_lock_sha256': sysbox_compat.sha256(Path('/work/project/build/sysbox-compat.lock.json')),
              'artifact_sha256': sysbox_compat.inventory(validation)}
    (validation / 'artifacts.lock.json').write_text(stable_json(record))

def main():
    sysbox_compat.architecture(LOCK['architecture'])
    if run(['dpkg', '--print-architecture']) != LOCK['architecture']:
        raise ValueError('builder architecture differs from selected lock')
    verify_catalogue(LOCK, Path('/work/catalogue-image-digests').read_text())
    LIC.mkdir(parents=True)
    shutil.copy2('/work/LICENSE', LIC / 'MIT')
    shutil.copy2('/work/GO-LICENSE', LIC / 'GO-LICENSE')
    shutil.copy2('/work/GO-PATENTS', LIC / 'GO-PATENTS')
    SOURCES.mkdir(parents=True)
    LOCAL.joinpath('bin').mkdir()
    LOCAL.joinpath('etc/containers').mkdir(parents=True)
    download(LOCK['sysbox_package'], Path('/work/sysbox.deb'))
    subprocess.run(['dpkg-deb', '--extract', '/work/sysbox.deb', '/work/sysbox'], check=True)
    for component, spec in LOCK['sources'].items():
        archive = SOURCES / (component + '.tar.gz')
        download(spec, archive)
        with tarfile.open(archive) as tf:
            for m in tf:
                if m.isfile() and is_notice(m.name):
                    dest = LIC / component / Path(*Path(m.name).parts[1:])
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(tf.extractfile(m).read())
    shutil.copytree('/work/sysbox/usr/share/doc', LIC / 'sysbox-package', dirs_exist_ok=True)
    ctr_source=Path('/work/containerd-source')
    extract_source(SOURCES/'containerd.tar.gz',ctr_source)
    ctr_version = LOCK['sources']['containerd']['version']
    if not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', ctr_version):
        raise RuntimeError('invalid locked containerd version')
    subprocess.run(['go','build','-buildvcs=false','-trimpath','-tags','netgo osusergo','-ldflags','-buildid= -s -w -X github.com/containerd/containerd/v2/version.Version='+ctr_version,'-o','/work/ctr','./cmd/ctr'],cwd=ctr_source,env=dict(os.environ,CGO_ENABLED='0',GOTOOLCHAIN='local',GOFLAGS='-mod=vendor -p=2'),check=True)
    ctr_build_info=run(['go','version','-m','/work/ctr'])
    if not re.search(r'\bCGO_ENABLED=0\b',ctr_build_info):
        raise RuntimeError('ctr has unaccounted C linkage; refusing redistribution')
    official_inventory=collect(LOCK,SOURCES,LIC,Path('/work/project/build/official-sources.lock.json'))
    rebuilt=rebuild_sysbox()
    binaries = {}
    for daemon in ('sysbox-runc', 'sysbox-mgr', 'sysbox-fs'):
        source = rebuilt / daemon
        shutil.copy2(source, LOCAL / 'bin' / daemon)
        binaries[daemon] = hashlib.sha256(source.read_bytes()).hexdigest()
    for daemon in ('sysbox-mgr', 'sysbox-fs'):
        root = LOCAL / 'lib/containers' / daemon
        root.joinpath('etc').mkdir(parents=True)
        for directory in ('dev','proc','sys','run','var','tmp'):
            root.joinpath(directory).mkdir(exist_ok=True)
        root.joinpath('tmp').chmod(0o1777)
        root.joinpath('etc/os-release').write_text(f'NAME="Talos"\nID=talos\nVERSION_ID=v{LOCK["talos"]}\n')
        for name in ('subuid', 'subgid'):
            root.joinpath('etc', name).write_text('sysbox:100000:65536\n')
        shutil.copy2(LOCAL / 'bin' / daemon, root / daemon)
        if daemon == 'sysbox-fs':
            for name in ('proc-mount-helper', 'sysfs-mount-helper'):
                pair_helper = root / name
                shutil.copy2(rebuilt / name, pair_helper)
                pair_helper.chmod(0o755)
                binaries[name] = sysbox_compat.sha256(pair_helper)
        shutil.copy2('/work/ctr', root / 'ctr')
        shutil.copy2('/work/supervisor', root / 'supervisor')
        helper('/bin/sh', root, '/bin/sh')
        programs = ('rsync', 'modprobe', 'iptables') if daemon == 'sysbox-mgr' else ('fusermount3',)
        for name in programs:
            helper(shutil.which(name), root, '/bin/' + name)
        if daemon == 'sysbox-mgr':
            xtables = Path('/usr/lib') / run(['dpkg-architecture', '-qDEB_HOST_MULTIARCH']) / 'xtables'
            plugins = sorted(xtables.glob('*.so'))
            if not plugins:
                raise RuntimeError('missing target xtables plugins')
            for path in plugins:
                helper(path, root)
        mounts = ''.join(f'    - source: {p}\n      destination: {p}\n      type: bind\n      options: [rbind, rshared, rw]\n' for p in ('/run', '/var'))
        # Socket readiness is checked inside the supervisor with a deadline;
        # a Talos path dependency would wait without that bound.
        config = f'''name: {daemon}
container:
  entrypoint: ./supervisor
  args: [{daemon}]
  environment: [PATH=/bin:/usr/bin:/usr/local/bin]
  mounts:
{mounts}  security:
    writeableSysfs: true
    rootfsPropagation: shared
    maskedPaths: []
    readonlyPaths: []
depends:
  - service: cri
restart: always
logToConsole: false
'''
        LOCAL.joinpath('etc/containers', daemon + '.yaml').write_text(config)
    metadata = []
    source_fallbacks = []
    for package in sorted(packages):
        fields = run(['dpkg-query', '-W', '-f=${binary:Package}\t${Version}\t${source:Package}\t${source:Version}', package]).split('\t')
        binary, version, source, source_version = fields
        copyright_file = Path('/usr/share/doc') / binary.split(':')[0] / 'copyright'
        if not copyright_file.is_file():
            raise RuntimeError('Missing package copyright: ' + binary)
        dest = LIC / binary.split(':')[0]
        dest.mkdir(exist_ok=True)
        shutil.copy2(copyright_file, dest / 'copyright')
        for license_file in Path('/usr/share/common-licenses').iterdir():
            if license_file.is_file():
                common = LIC / 'common-licenses'
                common.mkdir(exist_ok=True)
                shutil.copy2(license_file, common / license_file.name)
        source_fallbacks.extend(ubuntu_sources.download([source+'='+source_version],SOURCES,LOCK['apt_snapshot']))
        metadata.append({'binary': binary, 'version': version, 'source': source, 'source_version': source_version, 'provision': 'Corresponding source archive attached to the same release, including Debian/Ubuntu packaging and patches.'})
    hashes = {str(p.relative_to(SOURCES)): hashlib.sha256(p.read_bytes()).hexdigest() for p in SOURCES.rglob('*') if p.is_file()}
    source_inputs={str(p.relative_to(Path('/work/project'))):hashlib.sha256(p.read_bytes()).hexdigest() for p in Path('/work/project').rglob('*') if p.is_file()}
    integration_record['output_sha256'] = {name: binaries[name] for name in sysbox_compat.PRODUCTION_BINARIES}
    sysbox_compat.verify_pair(LOCAL, binaries, LOCK['architecture'])
    report = {'sysbox_compat': integration_record, 'inputs': LOCK, 'build_mode':'module-lock-generation' if os.environ.get('GENERATE_MODULE_LOCKS')=='1' else 'release', 'source_inputs_sha256':source_inputs, 'sysbox_build': 'Upstream mgr and its dependencies built before patching. Matched fs and runc include standard Sysbox Compat patches and ship with both static mount helpers. Runtime and helpers use checksum-locked sources and Go module inputs; linked static archives are identified by GNU linker maps.', 'binary_sha256': binaries, 'supervisor_sha256': hashlib.sha256(Path('/work/supervisor').read_bytes()).hexdigest(), 'ctr_build_info':ctr_build_info, 'official_source_inventory':official_inventory, 'packages': metadata, 'source_files_sha256': hashes, 'source_provision': 'Redistribute sources.tar.gz beside all images; licenses and NOTICE are in /usr/local/share/licenses/talos-sysbox. Matching library and application sources plus this repository build scripts permit rebuilding/relinking static LGPL components.'}
    report['ubuntu_source_fallbacks'] = source_fallbacks
    OUT.joinpath('build-metadata.json').write_text(stable_json(report))
    shutil.copy2(OUT / 'build-metadata.json', LIC / 'build-metadata.json')
    OUT.joinpath('manifest.yaml').write_text(f'''version: v1alpha1
metadata:
  name: sysbox
  version: {LOCK['sysbox']}
  author: michibiki.io
  description: Sysbox runtime and supervised node backends
  compatibility:
    talos:
      version: "= v{LOCK['talos']}"
''')


if __name__ == '__main__':
    main()
