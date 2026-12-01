#!/usr/bin/env python3
"""Build target-specific images and immutable composition records."""
import argparse
import hashlib
import gzip
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT_SCRIPTS = ('build.py','publish.py','build_validation_image.py','update_sysbox_compat.py',
                   'proc_transfer_operator.py','oracle_disk.py','disk_artifacts.py')
import sys
sys.path.insert(0, str(ROOT / 'build'))
import sysbox_compat


def select_lock(path=None, target=None):
    if target is not None:
        sysbox_compat.architecture(target)
    path = Path(path) if path else ROOT / ('versions.arm64.lock.json' if target == 'arm64' else 'versions.lock.json')
    lock = json.loads(path.read_text())
    actual = sysbox_compat.architecture(lock['architecture'])
    if target is not None and actual != target:
        raise ValueError('selected lock architecture does not match target')
    return path, lock


def archive_platform(archive, target=None):
    with tarfile.open(archive) as tf:
        entry, = json.load(tf.extractfile('manifest.json'))
        config = json.load(tf.extractfile(entry['Config']))
    actual = sysbox_compat.architecture(config['architecture'])
    if config['os'] != 'linux' or (target is not None and actual != target):
        raise ValueError('image archive platform does not match target')
    return {'architecture': actual, 'os': 'linux'}


def run(args, **kw):
    return subprocess.run(args, check=True, **kw)


def composition(lock, custom, variant):
    names = list(lock['standard_extensions'])
    if 'vmtoolsd-guest-agent' in names:
        raise ValueError('standard must not contain the VMware agent')
    if len(set(names)) != len(names):
        raise ValueError('duplicate extension')
    if variant == 'vmware':
        names.append('vmtoolsd-guest-agent')
    images = [lock['extensions'][name] for name in names]
    if not all(re.fullmatch(r'.+@sha256:[0-9a-f]{64}', x) for x in images):
        raise ValueError('official extension must be digest pinned')
    return {'variant': variant, 'architecture': lock['architecture'], 'talos': lock['talos'], 'sysbox': lock['sysbox'], 'imager': lock['imager'], 'base_installer': lock['base_installer'], 'catalogue': lock['catalogue'], 'extensions': [custom, *images]}


@contextmanager
def uncompressed_image_layer(stream):
    """Docker image stores may save the layer as raw tar or a gzip blob."""
    magic = stream.read(2)
    stream.seek(0)
    if magic == b'\x1f\x8b':
        with gzip.GzipFile(fileobj=stream, mode='rb') as decoded:
            yield decoded
    else:
        yield stream


def docker_to_oci(archive, output):
    platform = archive_platform(archive)
    output.mkdir()
    blobs = output / 'blobs/sha256'
    blobs.mkdir(parents=True)
    def blob(data, media):
        sha = hashlib.sha256(data).hexdigest()
        (blobs / sha).write_bytes(data)
        return {'mediaType': media, 'digest': 'sha256:'+sha, 'size': len(data)}
    with tarfile.open(archive) as tf:
        entry, = json.load(tf.extractfile('manifest.json'))
        config = blob(tf.extractfile(entry['Config']).read(), 'application/vnd.oci.image.config.v1+json')
        layers = []
        for path in entry['Layers']:
            with tf.extractfile(path) as raw, uncompressed_image_layer(raw) as layer:
                layers.append(blob(layer.read(), 'application/vnd.oci.image.layer.v1.tar'))
    manifest = blob(json.dumps({'schemaVersion': 2, 'mediaType': 'application/vnd.oci.image.manifest.v1+json', 'config': config, 'layers': layers}, separators=(',', ':')).encode(), 'application/vnd.oci.image.manifest.v1+json')
    manifest['platform'] = platform
    (output / 'index.json').write_text(json.dumps({'schemaVersion':2,'manifests':[manifest]}))
    (output / 'oci-layout').write_text('{"imageLayoutVersion":"1.0.0"}')
    return manifest['digest']


def archive_config_digest(archive):
    with tarfile.open(archive) as tf:
        entry, = json.load(tf.extractfile('manifest.json'))
        return 'sha256:'+hashlib.sha256(tf.extractfile(entry['Config']).read()).hexdigest()


def file_sha256(path):
    digest=hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def retag_archive(source, target, image):
    # imager names the archive after the base image. Rewrite only RepoTags
    # before docker load so no SideroLabs tag is overwritten or pushed.
    with tarfile.open(source) as src, tarfile.open(target, 'w') as dst:
        for m in src:
            stream = src.extractfile(m) if m.isfile() else None
            if m.name == 'manifest.json':
                entries = json.load(stream)
                if len(entries) != 1:
                    raise ValueError('expected exactly one installer image')
                entries[0]['RepoTags'] = [image]
                data = json.dumps(entries).encode()
                m.size = len(data)
                stream = io.BytesIO(data)
            dst.addfile(m, stream)


def archive_member(member):
    # Do not redistribute the build host's account/domain, IDs or timestamps.
    member.uid=member.gid=0
    member.uname=member.gname='root'
    member.mtime=0
    member.pax_headers={}
    return member


def source_archive(out, selected_lock, include_probe=False):
    # Most inputs are already compressed archives; a fast outer gzip keeps
    # large corresponding-source bundles practical on disposable CI runners.
    with (out/'sources.tar.gz').open('wb') as output, gzip.GzipFile(fileobj=output,mode='wb',filename='',mtime=0,compresslevel=1) as zipped, tarfile.open(fileobj=zipped,mode='w') as tf:
        tf.add(out/'evidence/sources', arcname='sources',filter=archive_member)
        tf.add(out/'evidence/build-metadata.json', arcname='build-metadata.json',filter=archive_member)
        project=out/'evidence/project'
        if hashlib.sha256((project/'versions.lock.json').read_bytes()).digest()!=hashlib.sha256(selected_lock.read_bytes()).digest():
            raise RuntimeError('Selected lock changed after the isolated build')
        tf.add(project,arcname='project',filter=archive_member)
        if include_probe:
            if not (out/'validation/corresponding-source').is_dir():
                raise RuntimeError('missing probe corresponding sources')
            tf.add(out/'validation/corresponding-source', arcname='sources/probe', filter=archive_member)
            tf.add(out/'validation/test-images.lock.json', arcname='probe-build-inputs.json', filter=archive_member)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--version', default='0.2.0')
    p.add_argument('--registry-prefix', default='ghcr.io/michibiki-io')
    p.add_argument('--builder', default=os.environ.get('BUILDX_BUILDER', 'default'))
    p.add_argument('--network', choices=('default','host'), default='default')
    p.add_argument('--output', type=Path)
    p.add_argument('--lock', type=Path)
    p.add_argument('--arch', choices=tuple(sysbox_compat.ELF_MACHINES))
    p.add_argument('--extension-only', action='store_true')
    p.add_argument('--with-probe', action='store_true', help='Include the optional fixed-source probe in existing release inputs')
    a = p.parse_args()
    if not re.fullmatch(r'\d+\.\d+\.\d+', a.version):
        p.error('version must be project semantic version without v')
    try:
        a.lock, lock = select_lock(a.lock, a.arch)
    except ValueError as error:
        p.error(str(error))
    arch = lock['architecture']
    out = (a.output or (ROOT / '.build' if arch == 'amd64' else ROOT / '.build' / arch)).resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out/'images.json').unlink(missing_ok=True)
    tag = f'v{a.version}-talos-v{lock["talos"]}'
    if arch != 'amd64':
        tag += '-' + arch
    extension = a.registry_prefix+'/talos-sysbox-extension:'+tag
    # An allowlisted staging context physically excludes configs/logs even if
    # a caller supplies a different .dockerignore or stores secrets nearby.
    with tempfile.TemporaryDirectory(prefix='sysbox-build-') as tmp:
        context = Path(tmp)
        for name in ('build', 'supervisor'):
            shutil.copytree(ROOT / name, context / name, ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        (context/'scripts').mkdir()
        for name in PROJECT_SCRIPTS:shutil.copy2(ROOT/'scripts'/name,context/'scripts'/name)
        shutil.copy2(a.lock, context / 'versions.lock.json')
        shutil.copy2(ROOT / 'LICENSE', context / 'LICENSE')
        common = ['docker','buildx','build','--builder',a.builder,'--network',a.network,'--platform','linux/'+arch,'--build-arg','GO_IMAGE='+lock['go'],'--build-arg','UBUNTU_IMAGE='+lock['ubuntu'],'--build-arg','APT_SNAPSHOT='+lock['apt_snapshot'],'--build-arg','CATALOGUE_IMAGE='+lock['catalogue'],'-f',str(context/'build/Dockerfile')]
        sysbox_compat.load_lock(context / 'build/sysbox-compat.lock.json')
        # Export into a fresh staging directory; failed builds cannot mix old
        # paired binaries, validation artifacts or source files with new ones.
        with tempfile.TemporaryDirectory(prefix='evidence-', dir=out) as staging:
            run([*common,'--target','evidence','--output','type=local,dest='+staging,str(context)])
            if (out/'evidence').exists(): shutil.rmtree(out/'evidence')
            shutil.move(staging, out/'evidence')
        run([*common,'--target','extension','--load','-t',extension,str(context)])
    run(['docker','save','-o',str(out/'extension.tar'),extension])
    metadata = json.loads((out/'evidence/build-metadata.json').read_text())
    assertions = sysbox_compat.verify_extension_archive(out/'extension.tar', metadata)
    (out/'extension-assertions.json').write_text(json.dumps(assertions, indent=2)+'\n')
    oci = out / 'extension-oci'
    if oci.exists(): shutil.rmtree(oci)
    digest = docker_to_oci(out/'extension.tar', oci)
    record = {'tag':tag, 'architecture':arch, 'extension':{'image':extension, 'oci_digest':digest}, 'installers':[]}
    source_archive(out,a.lock)
    if not a.extension_only:
        for variant in ('standard','vmware'):
            image = a.registry_prefix+'/talos-sysbox-installer-'+variant+':'+tag
            # This is the manifest of our local uncompressed OCI layout, not
            # the compressed manifest later published by docker push.
            inputs = composition(lock, 'oci-layout@'+digest, variant)
            destination = out / variant
            destination.mkdir(exist_ok=True)
            # Talos supports OCIPath in a custom profile. This avoids insecure
            # local registries while keeping official extensions as image refs.
            profile = {'baseProfileName':'installer','arch':arch,'platform':'metal','input':{'baseInstaller':{'imageRef':lock['base_installer']},'systemExtensions':[{'ociPath':'/input/extension-oci'}, *({'imageRef':ref} for ref in inputs['extensions'][1:])]}}
            # JSON is a YAML subset accepted by imager.
            profile_path = out / (variant+'.profile.yaml')
            profile_path.write_text(json.dumps(profile))
            # For a complete stdin profile, pinned Talos ignores input flags.
            # Keep the profile as the single authoritative input path.
            args = ['docker','run','--rm','-i','--platform','linux/'+arch,'--user',f'{os.getuid()}:{os.getgid()}','--network',a.network,'-v',str(out)+':/input:ro','-v',str(destination)+':/out',lock['imager'],'-']
            run(args,input=json.dumps(profile).encode())
            retag_archive(destination/('installer-'+arch+'.tar'), destination/'image.tar', image)
            archive_platform(destination/'image.tar', arch)
            run(['docker','load','-i',str(destination/'image.tar')])
            inputs['image'] = image
            (destination/'inputs.json').write_text(json.dumps(inputs,indent=2)+'\n')
            record['installers'].append(inputs)
    record['image_config_digests']={extension:archive_config_digest(out/'extension.tar')}
    record['image_archives']={extension:{'file':'extension.tar','sha256':file_sha256(out/'extension.tar')}}
    for installer in record['installers']:
        record['image_config_digests'][installer['image']]=archive_config_digest(out/installer['variant']/'image.tar')
        filename=installer['variant']+'-image.tar'
        shutil.copyfile(out/installer['variant']/'image.tar',out/filename)
        record['image_archives'][installer['image']]={'file':filename,'sha256':file_sha256(out/filename)}
    if a.with_probe:
        probe_image = a.registry_prefix + '/talos-sysbox-proc-transfer-probe:' + tag
        run([sys.executable, str(ROOT/'scripts/build_validation_image.py'), '--builder', a.builder,
             '--network', a.network, '--output', str(out/'validation'), '--image', probe_image, '--lock', str(a.lock),
             '--production-metadata', str(out/'evidence/build-metadata.json')])
        probe_lock = json.loads((out/'validation/test-images.lock.json').read_text())
        record['probe'] = {'image': probe_image, 'test_image_lock': probe_lock}
        shutil.copyfile(out/'validation/probe-image.tar', out/'probe-image.tar')
        record['image_config_digests'][probe_image] = archive_config_digest(out/'probe-image.tar')
        record['image_archives'][probe_image] = {'file': 'probe-image.tar', 'sha256': file_sha256(out/'probe-image.tar')}
        source_archive(out, a.lock, include_probe=True)
    (out/'images.json').write_text(json.dumps(record,indent=2)+'\n')


if __name__ == '__main__': main()
