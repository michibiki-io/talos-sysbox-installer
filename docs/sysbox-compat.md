# Sysbox Compat integration / Sysbox Compat の取り込み

## Contents / 目次

- [English](#english)
  - [Source selection and updates](#source-selection-and-updates)
  - [Build and activation](#build-and-activation)
  - [FUSE overlay and Cilium requirements](#fuse-overlay-and-cilium-requirements)
  - [Validation artifacts](#validation-artifacts)
  - [Approved operator verification](#approved-operator-verification)
  - [Evidence boundaries](#evidence-boundaries)
  - [Sysfs prerequisites and runtime route](#sysfs-prerequisites-and-runtime-route)
  - [Official-release actual-Talos checklist](#official-release-actual-talos-checklist)
- [日本語](#日本語)
  - [ソースの選択と更新](#ソースの選択と更新)
  - [ビルドと有効化](#ビルドと有効化)
  - [FUSE overlay と Cilium の要件](#fuse-overlay-と-cilium-の要件)
  - [検証用成果物](#検証用成果物)
  - [承認後の運用者検証](#承認後の運用者検証)
  - [検証結果の範囲](#検証結果の範囲)
  - [sysfs の前提と実行経路](#sysfs-の前提と実行経路)
  - [正式リリース後の実 Talos チェックリスト](#正式リリース後の実-talos-チェックリスト)

## English

### Source selection and updates

[build/sysbox-compat.lock.json](../build/sysbox-compat.lock.json) pins the `michibiki-io/sysbox-compat` main archive at `6b00ea1ff4ecc981374626f59fb40d9a28bfd5db`. This revision incorporates Sysbox v0.7.2. The archive has 71 files and SHA-256 `422c9468c24de4a99cbea36ccd55e29811e9114a6a63169e2a29a7425309967c`.

The builder downloads the immutable public archive, verifies its actual SHA-256 and complete regular-file inventory, then checks the upstream source manifest against the downstream root/fs/runc/ipc/libs/fuse revisions and repositories. Missing files, hash/revision differences, unsupported manifests, helper contracts, archive links/path traversal and patch scope stop the build. Nothing reads an inspection checkout or private evidence at build/runtime. There is no branch-following service.

Generate a candidate only after reviewing a specific upstream commit:

```sh
python3 scripts/update_sysbox_compat.py --revision FULL_COMMIT --output candidate-sysbox-compat.lock.json
# Review every changed input, the FD/argument contract, and component/tool compatibility.
# After accepting the diff, explicitly replace build/sysbox-compat.lock.json.
python3 -m unittest discover -s tests -v
python3 scripts/build.py --builder ISOLATED_BUILDER --output .build/selected-update
python3 scripts/build_validation_image.py --builder ISOLATED_BUILDER --output .build/selected-validation
```

The adapter verifies six Sysbox 0.7.2 source pins against the selected target lock, including the local `sysbox-fs/bazil` dependency. The production allowlist contains both mount helpers, their `fuse-mount-lookup.h` header, and the proc transfer, sysfs transfer, FUSE overlay mount and standard Cilium patches. The standard Cilium file retains its upstream name, `cilium-bpf-lab.patch`. The optional warning-Agent patch and build script are retained in the verified upstream source archive but never applied or built. The two additional standard patches must match their exact changed-path allowlists. Neither changes IPC, shared libraries, mgr or Go module manifests.

The updater refuses to overwrite the authoritative lock. It rejects changes to any approved production file even when upstream hashes were regenerated. A change to production inputs or their ABI requires a reviewed adapter and lock update like this one.

### Build and activation

The digest-pinned Go 1.26.10/Ubuntu builder uses the signed `20261001T000000Z` APT snapshot and read-only runtime Go modules. The build uses the upstream `protoc-gen-go` v1.36.10 and `protoc-gen-go-grpc` v1.5.1 pins to generate both IPC source files for each service. The corresponding-source bundle includes the generated files and the checksum-verified generator modules.

Build `sysbox-mgr` first from the unpatched tree, including its local runc dependency. The manager pin was checked against the Sysbox v0.7.2 tag when the lock was updated. The build checks that the embedded version and commit match the installer lock. Apply `proc-transfer.patch`, `sysfs-transfer.patch`, `fuse-overlay-mount.patch` and `cilium-bpf-lab.patch` in that order, with a zero-fuzz dry run for each. Build both `sysbox-fs` and `sysbox-runc` from that tree. Both mount helpers are statically linked from the same source archive. The builder checks the four binaries for target architecture, static linking, root ownership and mode 0755. The extension archive verifies the expected install paths and hashes, including the ELF architecture of the CRI runtime at `/usr/local/bin/sysbox-runc`. Both installer variants consume this extension.

The helper is installed at host `/usr/local/lib/containers/sysbox-fs/proc-mount-helper`, visible as backend `/proc-mount-helper`. The sysfs helper is installed alongside it at `sysfs-mount-helper`, visible as `/sysfs-mount-helper`. The supervisor sets both `--env=SYSBOX_PROC_TRANSFER_HELPER=/proc-mount-helper` and `--env=SYSBOX_SYSFS_TRANSFER_HELPER=/sysfs-mount-helper` in its actual CRI-containerd fs invocation. Caller environment variables do not configure the daemon. Owned backend supervision and mount propagation remain in place; both backends enter the CRI PID namespace and runtime registration uses the supported Talos 1.14 configuration documents. Install the complete installer in an approved maintenance operation, retaining all other required extensions. No machine-config switch or runtime filter change enables this path.

`build-metadata.json` records the integration revision, original archive/file/patch/helper hashes, upstream manifest, effective Go/protoc/generator inputs, build scope and paired binary SHA-256 values. Corresponding sources include original archives, patch, effective module locks, generated protobuf sources, linker maps and build recipes. Helper static-library owners use the existing signed-snapshot source/license collection; MIT helper notices, Apache-2.0 patch notices and the complete bazil BSD terms (`LICENSES/bazil-fuse.txt`) accompany them. Source-before-binary publication, immutable tags, anonymous release pulls and original archive recovery use the existing release mechanism.

### FUSE overlay and Cilium requirements

Nested rootful Docker with `fuse-overlayfs` requires both transfer helpers, an outer workload with `/dev/fuse` available, the kernel's default FUSE access setting, and the kernel APIs referenced by upstream. The installer supplies both helper settings for its fs backend. Upstream sysfs transfer is opt-in via `SYSBOX_SYSFS_TRANSFER_HELPER`, which the Talos supervisor already sets. [Upstream filesystem compatibility](https://github.com/michibiki-io/sysbox-compat/blob/6b00ea1ff4ecc981374626f59fb40d9a28bfd5db/docs/compatibility.md)

Cilium perf/JIT compatibility is compiled into the matched pair and needs no experiment flag. Stock installer configuration alone does not make it available. The workload must already have delegated bpffs and a BPF token. The host must provide cgroup v2, seccomp notification support with continuation and FD injection, and cgroup-scoped perf events. A trusted host process registers each job's cgroup in the protected `/run/sysbox/perf-output-lab` file and removes the registration after the job. Existing OCI seccomp denials take precedence. Default runc notifications do not authorize the host operation or broaden supported request shapes.

The fs backend bind-mounts `/run`, so it can see the host registration path when the operator provisions it. Its `/proc` is in the CRI PID context and its own `/sys/fs/cgroup` view must resolve the registered cgroup. The supervisor also binds host `/var` and `/dev` into the backend. Those binds do not provision bpffs delegation or a BPF token for the workload. The backend can use the host FUSE device if present, but the outer workload needs its own access to `/dev/fuse`. The backend does not bind host `/sys`. If the cgroup or other required resources are not visible to the component that uses them, this build cannot provide Cilium compatibility under that configuration. These are static configuration observations, not verification on Talos. [Upstream Cilium scope and prerequisites](https://github.com/michibiki-io/sysbox-compat/blob/6b00ea1ff4ecc981374626f59fb40d9a28bfd5db/docs/cilium-lab.md)

### Validation artifacts

The selected `tests/static/test_sysfs_oracle.py` runs in `build/assemble.py::build_validation`, alongside the existing proc lifecycle/verifier and sysfs/FUSE groups. Its result is recorded in `upstream-results.json`; any failure fails the build. Its 27 regressions cover differing inherited native backing, fresh checks of both views, inherited FUSE-only callers, write-policy protections, portable default interfaces/optional attributes, preserved security negatives and actual C thread/checkpoint command construction with `-Werror`, without mounts or network changes. No new packages or kernel modules are required.

The build also runs the selected upstream fs FUSE overlay and Cilium tests and the runc default-notification test. It records each expected test as passed, failed, skipped or not selected in `upstream-results.json` and requires these tests to pass. The fixed builder runs sysfstransfer, registration snapshot/root metadata, Network source/grandchild metadata, protected lookup/owning-container FUSE, bazil lookup identity/Getattr/READDIR dispatch, sysfs static checks and the four existing proc Go regressions and upstream `test_lifecycle.py` C/kernel tests and `test_proc_verifier.py` unprivileged syscall-stub regressions. The latter exercises the actual proc verifier entry points for all optional-entry absence combinations and rejects lost masks, read-only protections, malformed manifests and observation errors. These cover policy normalization, actual-TID acquisition without fallback, invalid-notification launch suppression, real-notification invalidation, signal/thread/process/exec lifecycle, parent-death cleanup and the helper alarm. Kernel/API failures fail the build; no seccomp relaxation obtains a pass. These tests do not run a Talos cluster.

`evidence/validation/` is separate from `evidence/rootfs/`. Its `artifacts.lock.json` records the launcher, container-exec wrapper, idle-probe program, upstream runtime sources, static proc/sysfs checkpoint helper/requester, real-path `thread-sysfs`, test-only failure helper and static ctr hashes. It also inventories the complete unchanged upstream oracle tree, copied inside the image at `/tmp/issue5-repo` during the build, before export. Both `runtime/sysfs_oracle.py` and `oracle/tests/runtime/sysfs_oracle.py`, plus `oracle/tests/static/test_sysfs_oracle.py`, are required hash-inventoried artifacts. The source lock also requires the shared module and static test. Missing, tampered or partial payloads fail closed. The launcher checks that oracle in the actual probe process root, including the hardcoded indirect observer route. No workspace path or fixture rewrite after export is needed. The checkpoint helper includes the production C source with test pauses and is never the installed helper.

The separate `validation-probe` target starts from the same fixed builder. It builds bubblewrap **0.12.0** from a public SHA-256-verified archive, and preinstalls C compiler, Python 3.12+, nsenter, unshare (util-linux) and ip (iproute2). It also includes ctr as a separate validation artifact. It records effective versions, matching signed-snapshot package sources and licenses. The default image user is UID/GID 1001. Verification installs no packages.

The post-merge release build uses `scripts/build.py --with-probe` to add the optional dedicated probe to the existing `images.json` release inputs. Its immutable tag is `talos-sysbox-proc-transfer-probe:vPROJECT-talos-vTALOS`. The existing publisher checks every selected tag before any push; staging retains the original `probe-image.tar` alongside all original installer archives before the `images.json` completion marker. Recovery validates the original archive checksum, config digest and tag before loading it. Older releases without a probe retain their three-image contract.

The common `sources.tar.gz` offering includes the original probe bubblewrap archive, every installed signed-snapshot package's matching source/packaging, notices, source hashes, effective versions and recipes. Existing production sources supply ctr's vendored upstream sources, the integration's checkpoint/helper sources and static-library sources/link maps. The inherited Go toolchain source and notices are included too. Sources become public through the existing release before any binary push. No separate publisher, authentication or service is introduced.

Only after actual anonymous manifest and all blob checks succeed does the release emit `test-images.lock.json`, using the existing `test_images` namespace and an exact public digest reference. The publisher checks the anonymous manifest hash and its configuration against the original archive. This generated release asset is the public operator input; no guessed digest is committed to `versions.lock.json`. Publication and anonymous retrieval remain **unrun until the authorized post-merge release**.

For CI and approved local validation, `scripts/build_validation_image.py` exports a digest/checksum-verified local archive and generated lock marked `distribution: local-archive-import-only`, `anonymous_pull_verified: false`. This explicitly unpublished route requires import into node CRI and is not evidence of public availability. CI also compares the probe's embedded production metadata with the installers' build metadata.

### Approved operator verification

Real Talos operations require separate approval naming the concrete node, generated probe image and temporary namespace/privileged launcher operations. The target must already have this build installed and `sysbox-runc` registered. Run the existing supporting Docker/kind/Helm/Service/default-runtime validation separately; the proc runner does not replace it.

The trusted launcher requires native amd64 or ARM64 matching its probe and artifact locks, Python **>=3.12**, initial User namespace root, CRI PID namespace/proc access, `CAP_SYS_ADMIN`, `CAP_SYS_PTRACE` (pidfd_getfd), `CAP_SETUID`, `CAP_SETGID`, `CAP_SYS_CHROOT`, and access to the CRI socket. It uses the image's fixed ctr/nsenter/Python and checkpoint helper. An authorized privileged hostPID Pod on the exact node supplies that context; the actual probe remains a nonprivileged UID/GID 1001 Sysbox Pod with the production filter. Namespace identities are captured independently from `/proc/1/ns/{pid,user}` in the trusted launcher, never inferred inside the probe.

The launcher mounts only `/usr/local` and `/run/containerd` from the host, both read-only. It uses `/run/containerd/containerd.sock` for both the probe and owned backends. With Talos 1.14.5 workload isolation enabled, hostPID joins the CRI PID namespace rather than the initial host PID namespace. After checking the initial UID map, the launcher verifies the socket's kernel SO_PEERCRED root UID/GID, pins its live peer with pidfd and requires matching PID/User namespaces. Sysbox mgr/fs and runc must share that CRI PID context. No system-containerd socket or host filesystem change is required. An [independent socket-peer spike](test-evidence/issue-19-cri-peer-spike.json) confirmed root credentials and matching PID/User namespaces on the retained experimental VM; it did not exercise the final Python launcher or pidfd lifecycle cases.

The result field `namespace_context: "cri"` names the reference bound to the verified CRI socket peer; it does not itself measure separation from the initial host PID namespace. That separation is recorded by the independent node-side namespace capture in the native evidence.

For the public route, obtain the completed release's `test-images.lock.json` asset, render it with the same operator command, and create only the namespace, probe and launcher manifests. The renderer uses the exact `image@sha256` reference and `IfNotPresent`; no bootstrap/import is needed. After readiness, transfer that public lock to the launcher and run the same verification/result commands below. If publication or anonymous checks have not succeeded, there is no public lock to use.

The probe security context reproduces UID/GID 1001, `runAsNonRoot: true`, `allowPrivilegeEscalation: false`, capabilities `drop: [ALL]`, and Kubernetes `seccompProfile: Unconfined` for the outer profile only. The Sysbox production filter remains required: the independent process check demands `Seccomp: 2`, `CapEff: 0` and `NoNewPrivs: 1`. No runtime filter is disabled.

For the local-archive route, the image build also exports `tools/ctr` and its artifact lock from the fixed isolated builder. The renderer includes a temporary bootstrap Pod using the **existing public BusyBox digest in `versions.lock.json`**, initial-user root and only the CRI socket mount. It runs the source-built static ctr after SHA-256 verification; BusyBox provides file transport and hashing. This gives Talos an import path without SSH, a pre-existing shell, package installation or a registry. Include the bootstrap's trusted socket access and temporary image import in the operation approval. Workstation Docker loading alone does not populate Talos CRI.

Render manifests offline (output contains private target/token information, mode 0600):

```sh
python3 scripts/proc_transfer_operator.py \
  --test-image-lock .build/validation/test-images.lock.json \
  --expected-node AUTHORIZED_NODE --output .validation/private-operation
```

The output contains a unique namespace, a public bootstrap, a dedicated probe and trusted launcher. The latter two use `imagePullPolicy: Never`. After target/image/operation approval, use explicit kubeconfig/context for each command:

```sh
kubectl --kubeconfig CONFIG --context CONTEXT create -f .validation/private-operation/namespace.json
kubectl --kubeconfig CONFIG --context CONTEXT create -f .validation/private-operation/bootstrap.json
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE wait --for=condition=Ready pod/proc-transfer-bootstrap --timeout=120s
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE exec -i proc-transfer-bootstrap -- \
  sh -ceu 'cat > /tmp/ctr; chmod 755 /tmp/ctr' < .build/validation/tools/ctr
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE exec proc-transfer-bootstrap -- sha256sum /tmp/ctr
# Compare to bootstrap_ctr_sha256 in test-images.lock.json BEFORE executing ctr.
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE exec -i proc-transfer-bootstrap -- \
  sh -ceu 'cat > /tmp/probe-oci.tar' < .build/validation/probe-oci.tar
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE exec proc-transfer-bootstrap -- sha256sum /tmp/probe-oci.tar
# Compare to proc_transfer_probe.archive_sha256 BEFORE importing.
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE exec proc-transfer-bootstrap -- \
  /tmp/ctr --address /run/containerd/containerd.sock --namespace k8s.io images import /tmp/probe-oci.tar
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE exec proc-transfer-bootstrap -- \
  /tmp/ctr --address /run/containerd/containerd.sock --namespace k8s.io images ls
# Verify the imported local_tag manifest digest equals oci_digest in the lock.
kubectl --kubeconfig CONFIG --context CONTEXT create -f .validation/private-operation/probe.json
kubectl --kubeconfig CONFIG --context CONTEXT create -f .validation/private-operation/launcher.json
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE wait --for=condition=Ready pod/proc-transfer-probe pod/proc-transfer-launcher --timeout=120s
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE exec -i proc-transfer-launcher -- \
  sh -ceu 'cat > /tmp/test-images.lock.json' < .build/validation/test-images.lock.json
# Obtain CONTAINER from probe.status.containerStatuses[0].containerID (strip containerd://).
# TOKEN and OWNED_NAMESPACE come from private-operation/operation.json. Keep them private.
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE exec proc-transfer-launcher -- \
  python3 /opt/proc-transfer/launcher.py --container CONTAINER --token TOKEN \
  --metadata /opt/production-build-metadata.json --image-lock /tmp/test-images.lock.json \
  --result /tmp/result.json --log /tmp/private.log
kubectl --kubeconfig CONFIG --context CONTEXT -n OWNED_NAMESPACE exec proc-transfer-launcher -- cat /tmp/result.json
# In a finally/cleanup step even on failure, delete only the unique owned namespace:
kubectl --kubeconfig CONFIG --context CONTEXT delete namespace OWNED_NAMESPACE --wait=true --timeout=120s
```

The launcher refuses unrelated processes, pins the owned probe by pidfd, derives its mapped UID/GID for credential verification, validates the imported OCI digest, actual probe image and bwrap/Python/compiler/nsenter/unshare (util-linux)/ip (iproute2) hashes, every validation artifact hash and the installed production binaries’ hashes and ownership, and checks `/proc/BACKEND/exe` against the downstream fs hash, the running backend's helper environment/path/ownership, and its initial User/CRI PID namespaces. Containerd's selected image reference (including its CRI config-ID alias) must resolve to the locked manifest digest. The idle-probe token prevents accidental use against another workload. Production binary hashes must match the downstream build embedded in this particular validation image.

Each exec allocates one private mode-0700 directory below the launcher Pod's `/tmp`, ignoring `TMPDIR`. The fixed ctr receives `--fifo-dir=/proc/OWN_PYTHON_PID/root/ABSOLUTE_PRIVATE_DIRECTORY` (the absolute path appended after `root`); hostPID and the live wrapper process let both client and CRI daemon/shim resolve the same FIFO inodes. A Pod-only `/tmp` spelling is insufficient for the daemon. The wrapper verifies directory identity/mode, keeps it alive through the exec deadline (1–600 seconds) and, on exceptions/cancellation, through the bounded 15-second deletion attempt for only its unique exec ID, then removes it. Cleanup failures remain failures requiring owned-namespace cleanup. Host containerd mounts remain read-only.

Actual-path execution uses ctr task exec with UID/GID 1001 and retains the runtime filter. It runs the unchanged original bwrap command, PID/User/seccomp checks, registered mask/read-only/detach protections, recursive read-only procfs, existing `/sys` bind, both real nonleader mount cases and 500 concurrent mounts with reaping. The stress exec has a 300-second deadline plus bounded cleanup allowance; interruption force-deletes only its unique server exec ID. Failed/time-limited checks never mark cleanup passed; deletion of the owned namespace remains a separate operator step. Helper arguments remain outer-User-namespace UID/GID 1001; host-mapped IDs are used only for process credential checks. It additionally runs the actual sysfs/FUSE suite described below, all four proc and seven sysfs rejection modes, and each filesystem’s 32 leader/nonleader checkpoint cases. Only these direct-helper fixtures enter via trusted nsenter to create their own listener; they do not alter any service or running process's filter. Each fixture closes descriptors and reaps uniquely identified owned actors. A final independent containerd process inventory must show only the pinned idle probe before cleanup passes; `namespace_cleanup` stays unrun for the separate operator deletion. The result distinguishes actual-path and checkpoint checks. Missing capabilities/APIs, wrong versions/hashes, observer errors and timeouts fail rather than skip. Preserve raw logs privately; publish only sanitized result JSON and record the final namespace cleanup outcome separately. If cache cleanup is approved too, use the bootstrap ctr to remove only this generated `local_tag` after deleting the probe/launcher Pods; never prune the node image store. Then delete the owned namespace (including bootstrap).

### Evidence boundaries

The targets are amd64 and ARM64 Talos 1.14.8/kernel 6.18.67-talos (ARM64 runtime verification is UNRUN) with Sysbox 0.7.2, standard and VMware installers. Historical v0.3.1 proc/protection/sys-bind and supporting-runtime results are baseline evidence only. Its UID1001 bwrap fresh-sysfs shared/new Network × RW/RO diagnostic failed EPERM. The separate lower-level unshare diagnostic returned EINVAL even for its bind control; it is a different entry path. Neither old artifact nor upstream arm64/PoC results prove this changed build works on actual Talos.

The inherited v0.4.0 official oracle stopped on regular `bonding_masters` after a successful fresh nested mount. Later diagnostic corrections passed ten sysfs subcases, 79 distinct proc/sysfs checks across a full run and four lifecycle replays, and seven supporting runtime checks on amd64 Talos 1.12.6/VMware. Those modified diagnostic fixtures are not packaged here and do not verify changed official artifacts. Those results do not cover the newly built installer/probe pair.

The unchanged v0.4.1 actual-Talos official suite passed the original proc/bwrap/protection checks and eight fresh-sysfs cases, then FAILED at interleave: inherited native class/net was compared with the newly entered Network. Later checks were UNRUN. A separate diagnostic found that the per-request virtual-net FUSE view matched its independent observer. That diagnostic and upstream static passes are inherited evidence only, not a pass for these rebuilt artifacts.

The source contract for the mount helpers remains `proc-sysfs-transfer-v1-thread-pidfd`. The new production, artifact and image profile is `sysbox-compat-v1`, and both `sysbox-fs` and `sysbox-runc` embed `+sysbox-compat.REVISION12`. Their SHA-256 values and the helper hashes are recorded under `sysbox_compat` in the build metadata. Use an installer and probe from the same build inputs and outputs.

Before merge, focused downstream tests, selected upstream fixed-builder tests, both installer/probe/source exports, offline release-asset checks and latest-head Test CI (static/unit/build checks on native amd64 and ARM64 runners; runtime E2E is recorded separately) must be recorded separately. A compiler/unit-test pass does not establish runtime mount behavior. Failed, conditional-skipped and UNRUN checks remain distinct. Full builds and CI are separate from the focused local edit/test stage. Talos-in-Docker is available only through explicit Test workflow_dispatch with run_runtime=true (default false), never automatically on PRs; record it as UNRUN unless separately executed. ARM64 runtime checks are UNRUN for this implementation. Native builds retain the same embedded kernel/seccomp unit and helper checks on both targets.

Official publication and anonymous pulls of changed release artifacts remain **UNRUN** until release. For Issue #19, the owner authorized a disposable amd64 sandbox for installation, reboot and runtime checks with the previous binaries. [The limited spike](test-evidence/issue-19-spike.json) is inherited diagnostic evidence, not validation of this final build. The Issue #19 local Standard amd64 installer/probe pair passed the final Python launcher and all 79 proc/sysfs checks: [sanitized result](test-evidence/issue-19-native-proc.json). [Native evidence](test-evidence/issue-19-native.json) records producer source/binary/supervisor hashes, installed-file checks, CRI namespace identity, removal of spike-only settings, fresh supported runtime registration and owned-resource cleanup. This was a configuration reset on an existing sandbox, not a fresh OS installation. After the probe, mgr/fs restarts and Docker/privileged-child/kind/Helm/DNS/default-Pod checks passed. Talos reports no health probe for these extension services (`?`); Running and subsequent runtime success are the evidence, not a claimed health-probe pass. Unavailable disposable fixtures are UNRUN with their prerequisite reason, never silently omitted or treated as passes.

### Sysfs prerequisites and runtime route

Enabled sysfs requires a registered `/sys` root/protection snapshot, readable requester mountinfo, live owned requester thread and a real `/tmp` directory in the registered outer container root. Minimal OCI roots without those prerequisites are unsupported and fail closed. Source-root acquisition, child/shared Network ownership, inherited RO/security floors, masks, detach/remount denial and mapped-root/nonleader rules remain upstream production policy. Do not remove protection or change host filesystems to make a fixture pass.

The existing operator renderer produces manifests plus `operation.json` with the launcher command template. The documented `launcher.py` command above runs `sysfs_runtime.py` through production ctr exec as outer UID/GID1001, CapEff0, NNP1 with Sysbox seccomp mode2. Its executable route runs unchanged upstream `thread-sysfs` fixtures for shared/new Network × RW/RO using the original bwrap path, repeats all four with `unshare --user --map-root-user`, then runs `sysfs-interleave.py` in an owned child Network and `sysfs-write-policy.py` as capable direct-child mapped root after it creates and proves ownership of its own fresh Network.

Fresh `sysfs-network.py` mounts use `check_fresh_network()` to validate both `/sys/class/net` and `/sys/devices/virtual/net`. Inherited interleave and the dentry absent-interface phase use `check_fuse_network()` only for `/sys/devices/virtual/net`, whose FUSE view follows the requester Network; inherited native class/net retains its mount-time Network and is not compared with the new observer. Interleave retains parent priming, two child Networks, shared-FD continuation/rewind, raw/high-level listing, metadata and negative lookups. Write-policy checks only the protected FUSE virtual-net target.

The shared oracle derives the expected interface names, ifindex and MTU independently through rtnetlink in the observer Network. It permits extra default interfaces and the exact regular `bonding_masters` attribute only when absent from that independent interface set; unknown entries, malformed types/metadata, foreign names and observer errors still fail. Hardware-specific lists or optional-attribute presence are not prerequisites. The write-policy preflight precedes all writable opens; nobody ownership, denial and unchanged MTU remain required. The thread fixture asserts requester TID/leader separation, independent observer metadata/listing, source identity and unchanged leader interfaces. The interleave fixture preserves upstream cookie semantics: nonzero continuation across Network/list changes is undefined (empty/truncated/EIO allowed), must never leak foreign names, and rewind must yield the exact current set. Lookup/Getattr/Readlink, genuine absence, backing-symlink rejection and explicit acquisition errors retain upstream assertions. Selected Go tests exercise inode identity, fresh attributes, error propagation and READDIR dispatch.

The launcher separately enters only its owned sandbox via trusted nsenter for direct helper rejection and checkpoint matrices. Test-only helpers remain in the validation payload; none enter production rootfs or configure the installed backend. `result.unrun` records the following unavailable prerequisites independently:

- Failure injection: requires a separately approved disposable Sysbox daemon with the test-only `sysfs-failure-helper`, compiled for backend `/sysfs-mount-helper` and task switch `/tmp/issue5-failure-switch` visible identically in caller/helper views. Run `python3 /opt/proc-transfer/runtime/sysfs-failures.py /tmp/issue5-failure-switch` and repeat with `2` and `20` for EIO/ENOENT/ENOTDIR setup failures. Require raw getdents/high-level EIO and unchanged failed-mount target. Never reconfigure the installed consumer daemon. Without that disposable environment: UNRUN, reason “separate failure-helper daemon unavailable”.
- Complete policy/dentry: requires a disposable container with non-default masks, RO paths and nested protective mounts set **before registration**, including masked `lo/ifalias` and RO self-bind `lo/statistics`. No daemon change is needed. Run the four thread-sysfs cases there and `python3 /opt/proc-transfer/runtime/sysfs-dentry-protection.py` as the capable mapped direct-child observer in its own Mount namespace. Require source identity/mount ID/floors, protected dentry preservation, missing/rejected lookups and detach/remount denial. Omit `--failure-switch` on the installed-helper route. Without this container: UNRUN, reason “pre-registration protective container unavailable”.
- Outer mapped-root write policy: requires a separately registered mapped-root disposable container where the script can create and prove ownership of a fresh Network. Run `sysfs-write-policy.py` there as outer UID0 and repeat as capable direct-child root; require nobody ownership, denied writes and unchanged MTU. The default UID1001 probe covers only the latter. Without that registered root container: UNRUN with that reason.

### Official-release actual-Talos checklist

Every item below is currently UNRUN for changed official artifacts. Execute only after release and concrete operation approval; record each result with the exact official digest/profile and sanitized evidence.

1. Verify source-before-binary offering, complete licenses/notices (including bazil BSD), source/archive/config identities, immutable tags and anonymous manifest/all-blob access; verify each release asset is below 2 GiB.
2. Approve the exact standard or VMware installer and probe digest, target and maintenance/rollback procedure. Preserve required extensions, workloads, PVCs and existing RuntimeClass. After approved install/reboot, verify root ownership, mode 0755 and hashes of fs, runc and both mount helpers, embedded identity, both helper envs, actual backend executable/namespaces, readiness and owned restart/recovery.
3. Render the dedicated probe/launcher, verify only read-only `/usr/local` and `/run/containerd` host mounts, original UID/GID1001/CapEff0/NNP1/production seccomp and fixed image/tool/oracle hashes. Run the launcher command above. Keep raw diagnostics private.
4. Require unchanged proc original-bwrap/protection/sys-bind/nonleader/stress success; fresh sysfs shared/new Network × RW/RO and mapped-root/nonleader success; security floors, mask/RO inheritance, remount/move/detach rejection; fresh checks of both views and inherited FUSE-only interleave/dentry/write-policy, FUSE netlink/listing/metadata/offset/rewind/identity/error behavior; all proc/sysfs rejection and lifecycle matrices with owned cleanup.
5. Run the three separately provisioned fixture categories above; record each UNRUN reason if its environment is unavailable. Failure-helper tests must never target the installed consumer. Complete-policy/dentry tests use pre-registration container protection without daemon changes. Optional dentry failure injection belongs only to the separate failure-helper daemon.
6. Run supporting direct Docker, privileged child, kind Ready, Helm rollout, Service DNS/TCP, recreated child/identity and default-runtime checks separately. Confirm workloads/PVCs/RuntimeClass are preserved.
7. Independently verify only the idle probe remains, private FIFO/actors/helpers are reaped, delete only the owned namespace and, if approved, the exact temporary image reference. Record namespace cleanup separately; never prune unrelated resources. Publish sanitized PASS/FAIL/UNRUN outcomes, prerequisites and limitations without private identifiers.

## 日本語

### ソースの選択と更新

[build/sysbox-compat.lock.json](../build/sysbox-compat.lock.json) は、`michibiki-io/sysbox-compat` の main をコミット `6b00ea1ff4ecc981374626f59fb40d9a28bfd5db` に固定します。このコミットには Sysbox v0.7.2 が含まれます。アーカイブは71ファイルで、SHA-256 は `422c9468c24de4a99cbea36ccd55e29811e9114a6a63169e2a29a7425309967c` です。

builder は公開 immutable archive を取得し、実際の SHA-256、全通常ファイルの hash、upstream manifest、root/fs/runc/ipc/libs/fuse の revision と repository を照合します。
不足、不一致、未対応の manifest/helper 契約、archive の link や path traversal、patch 範囲の違いで停止します。
調査用 checkout や非公開の証跡を build/runtime の入力にせず、floating branch の自動追従も行いません。

更新時は特定 commit をレビューし、英語節の `scripts/update_sysbox_compat.py` で新しい候補ファイルを生成します。
6 component adapter は `fuse` を既存 `versions.lock.json` の `sysbox-fs/bazil` pin（`nestybox/fuse`、revision `5ce319439091b08f33b149cb2482039f1b0a24fe`）へ対応させます。
component 集合の不足、追加、未知の項目、repository/revision/hash の不一致、未対応の recipe/ABI 契約は拒否します。
本番入力は、2個のマウントヘルパーと共有ヘッダー `fuse-mount-lookup.h`、proc transfer、sysfs transfer、FUSE overlay mount、標準 Cilium の4パッチです。標準 Cilium パッチは上流のファイル名 `cilium-bpf-lab.patch` を維持します。別配布の warning Agent 用パッチとビルドスクリプトは照合対象のソースアーカイブに含まれますが、適用もビルドもしません。追加2パッチの変更先はパス単位の許可リストと完全一致させ、IPC、共有ライブラリ、mgr、Go モジュール定義に触れないことを確かめます。

候補を生成する updater は正本を上書きせず、上流がハッシュを更新していても、承認済みの本番入力と異なる候補を拒否します。本番入力や ABI を変える場合は、今回と同様に取り込み処理とロックをレビューします。

### ビルドと有効化

digest を固定した Go 1.26.10/Ubuntu builder は、署名付き APT snapshot `20261001T000000Z` と読み取り専用のランタイム用 Go module を使います。上流と同じ `protoc-gen-go` v1.36.10 と `protoc-gen-go-grpc` v1.5.1 で、各サービスの IPC ソースを生成します。生成したファイルと checksum を検証した生成ツールの Go module を対応ソースに含めます。

`sysbox-mgr` はローカルの runc 依存も含めて未パッチの状態で先にビルドします。ロックの更新時に manager のコミットを Sysbox v0.7.2 タグと照合しました。ビルド時は、成果物に埋め込まれたバージョンとコミットを installer のロックと照合します。その後、proc transfer、sysfs transfer、FUSE overlay mount、標準 Cilium の順に各パッチを dry-run し、fuzz なしで適用します。パッチ済みの同じツリーから `sysbox-fs` と `sysbox-runc` をビルドし、同じアーカイブから2個のマウントヘルパーを静的リンクします。ビルド時に4実行ファイルのアーキテクチャ、静的リンク、root 所有、モード0755を確認します。両 installer が使う共通 extension では配置先とハッシュを照合し、CRI 用の `/usr/local/bin/sysbox-runc` は ELF アーキテクチャも確認します。

helper の host path は `/usr/local/lib/containers/sysbox-fs/proc-mount-helper`、backend 内の path は `/proc-mount-helper` です。
sysfs helper も同じ場所の `sysfs-mount-helper` として配置し、backend 内では `/sysfs-mount-helper` になります。
supervisor が同じ fs backend に `--env=SYSBOX_PROC_TRANSFER_HELPER=/proc-mount-helper` と `--env=SYSBOX_SYSFS_TRANSFER_HELPER=/sysfs-mount-helper` を設定します。
コンテナ caller の環境変数で daemon を変更することはできません。
所有 backend の監督と mount propagation を維持します。両 backend は CRI PID namespace に入り、runtime 登録は Talos 1.14 の設定文書を使用します。
承認された保守操作で、他に必要な extension を含む installer 全体を導入します。
有効化のための machine-config switch や runtime filter の変更はありません。

provenance は revision、元 archive と各入力の hash、patch/helper の hash、実効 Go/protoc/generator、ビルド範囲、生成 binary の hash を記録します。
対応ソースは元 archive、patch、実効 module lock、生成 protobuf、linker map、recipe を含みます。
helper が実際にリンクした static library の package にも、既存の署名付き snapshot から対応ソースと license を収集します。
MIT helper、Apache-2.0 patch、bazil BSD 全条項（`LICENSES/bazil-fuse.txt`）を収録し、ソース先行公開、tag 不変、匿名 pull、元 archive の復旧は既存 release 機構を使います。

### FUSE overlay と Cilium の要件

入れ子の rootful Docker で `fuse-overlayfs` を使うには、両方の transfer helper、外側ワークロードから利用できる `/dev/fuse`、カーネルの既定の FUSE アクセス設定と上流が定めるカーネル API が必要です。上流では `SYSBOX_SYSFS_TRANSFER_HELPER` を設定すると sysfs transfer が有効になります。Talos の supervisor はすでにこの設定を行っています。[上流のファイルシステム互換条件](https://github.com/michibiki-io/sysbox-compat/blob/6b00ea1ff4ecc981374626f59fb40d9a28bfd5db/docs/compatibility.md)

Cilium の perf/JIT 互換は2本のバイナリに組み込まれ、試験フラグは不要です。標準 installer を導入しただけでは利用できません。ワークロードには委譲済み bpffs と BPF トークンが必要です。ホストには cgroup v2、要求の続行と FD 注入が可能な seccomp 通知、cgroup 単位の perf イベントが必要です。信頼できるホストプロセスが、保護された `/run/sysbox/perf-output-lab` にジョブごとの cgroup を登録し、終了後に登録を削除します。runc が既定で通知を送ってもホスト側の認可にはならず、既存の OCI seccomp による拒否が優先されます。

fs backend は `/run` を bind mount するため、ホストが用意した登録ファイルを参照できる構成です。`/proc` は CRI の PID コンテキストを使います。登録した cgroup は backend 自身の `/sys/fs/cgroup` から参照できる必要があります。supervisor はホストの `/var` と `/dev` も backend に bind mount しますが、これらはワークロードへの bpffs 委譲や BPF トークンの発行を行うものではありません。backend がホストの FUSE デバイスを参照できても、外側ワークロードには別途 `/dev/fuse` へのアクセスが必要です。ホストの `/sys` は backend に bind mount しません。必要な資源を利用側から参照できない構成では、このビルドに機能が含まれていても利用できません。ここで確認したのは構成上の条件であり、Talos での実動作は未検証です。[上流の Cilium 互換範囲と前提](https://github.com/michibiki-io/sysbox-compat/blob/6b00ea1ff4ecc981374626f59fb40d9a28bfd5db/docs/cilium-lab.md)

### 検証用成果物

`build/assemble.py::build_validation` で `tests/static/test_sysfs_oracle.py` を既存の proc lifecycle／verifier、sysfs／FUSE 群とともに選択実行します。
結果は `upstream-results.json` に記録し、失敗時は build を失敗させます。
27回帰検査で、継承 native backing の差、新規 mount の両 view、継承 FUSE 専用 caller、write-policy 保護、既定 interface／任意属性の移植性、保護違反の拒否、C thread／checkpoint の実 command 構築を `-Werror` で検査し、mount や Network の変更は行いません。
新しい package や kernel module は不要です。

選択した上流の fs FUSE overlay／Cilium テストと runc の既定通知テストも実行します。`upstream-results.json` に各テストの合格、失敗、スキップ、未選択を記録し、すべての合格をビルドの条件とします。

固定 builder で sysfstransfer、登録 snapshot／root metadata、Network source／grandchild metadata、FUSE 保護 lookup／owning container、bazil identity／Getattr／READDIR dispatch、sysfs static 検査、既存 proc Go 回帰4件、`test_lifecycle.py`、非 privileged の syscall stub を使う `test_proc_verifier.py` を実行します。
後者は実 proc verifier の entry point を使い、任意項目の不在の全組み合わせを検査し、mask や read-only 保護の欠落、不正な manifest、観測エラーを拒否します。
policy normalization、実際の TID の取得と fallback 不在、失効した通知での起動抑止、実通知の失効、signal/thread/process/exec、親終了時の回収、helper alarm を検査します。
kernel/API エラーは build の失敗とし、seccomp の緩和で合格を得ません。
Talos cluster は操作しません。

`evidence/validation/` は `evidence/rootfs/` から分離します。
`artifacts.lock.json` に launcher、exec wrapper、idle probe、upstream runtime source、proc／sysfs の static checkpoint helper/requester、実経路 `thread-sysfs`、検査専用 failure helper、ctr の hash を記録します。
上流 oracle tree 全体も inventory に含め、image のビルド時に `/tmp/issue5-repo` へ配置します。
`runtime/sysfs_oracle.py` と `oracle/tests/runtime/sysfs_oracle.py`、`oracle/tests/static/test_sysfs_oracle.py` は hash inventory の必須項目です。
source lock でも共有 module と static test を必須にし、欠落、改変、不完全な payload は拒否します。
launcher は固定の間接 observer 経路を含め、実 probe の process root で hash を照合します。
workspace path や export 後の fixture 書き換えは不要です。
検査 helper は production C source に確認地点を加えたもので、production helper として導入しません。

別 target の `validation-probe` は同じ固定 builder を使い、公開 SHA-256 固定ソースから bubblewrap 0.12.0 をビルドします。
C compiler、Python 3.12 以降、nsenter、unshare（util-linux）、ip（iproute2）を事前に導入し、実効版、snapshot package の対応ソースと license を収録します。
ctr は別の検証用 artifact として収録します。
既定ユーザーは UID/GID 1001 で、検証中に package を導入しません。

merge 後の既存 release は `scripts/build.py --with-probe` で専用 probe を任意の追加 image として `images.json` に含めます。
tag は `talos-sysbox-proc-transfer-probe:vPROJECT-talos-vTALOS` で固定します。
既存 publisher が全 tag を事前確認し、元の `probe-image.tar` を installer archive とともに保持してから、最後に完了 marker を添付します。
復旧時は元の checksum、config digest、tag を照合してから読み込みます。
probe のない過去 release の3 image 契約も維持します。

共通の `sources.tar.gz` に bubblewrap の元 archive、導入済み snapshot package の対応ソースと packaging、notice、hash、実効版、recipe を追加します。
既存の source offering にある ctr の vendored source、checkpoint/helper の upstream source、static library の source と linker map も使います。
継承した Go toolchain の source と notice も収録します。
対応ソースを既存 release で公開してから binary を push し、publisher、認証、service は追加しません。

実際の匿名 manifest と全 blob の確認後にだけ、release asset の `test-images.lock.json` を生成します。
既存の `test_images` に公開 digest を記録し、匿名 manifest の hash と config を元 archive に照合します。
架空の digest を `versions.lock.json` へ追加しません。
実公開と匿名取得は、許可された merge 後の release まで未実施です。

CI と承認済みの local 検証では、checksum と digest を固定した archive を出力します。
生成 lock は `distribution: local-archive-import-only` と `anonymous_pull_verified: false` を明示します。
この経路には node CRI への import が必要で、公開取得の証拠にはなりません。
CI では probe に収録した production metadata と両 installer の metadata も照合します。

### 承認後の運用者検証

実 Talos 操作には、対象 node、生成 probe image、一時 namespace と privileged launcher の操作を指定する別承認が必要です。
対象には今回の build が導入済みで、`sysbox-runc` が登録済みである必要があります。
既存の Docker/kind/Helm/Service/default-runtime 検証は別途維持します。

trusted launcher は probe と artifact lock に一致する native amd64 または ARM64、Python 3.12 以降、initial User namespace の root、CRI PID/proc へのアクセス、`CAP_SYS_ADMIN`、`CAP_SYS_PTRACE`、`CAP_SETUID`、`CAP_SETGID`、`CAP_SYS_CHROOT`、CRI socket を要求します。
承認済み hostPID privileged Pod がこの環境を用意し、実 probe は production filter を保持する UID/GID 1001 の非 privileged Sysbox Pod として動きます。
ホスト namespace は trusted launcher の `/proc/1/ns/{pid,user}` から独立して取得します。

launcher の host mount は `/usr/local` と `/run/containerd` だけで、どちらも read-only です。
probe と所有 backend の両方に `/run/containerd/containerd.sock` を使用します。
Talos 1.14.5 の workload isolation 有効時、hostPID Pod は実ホスト初期 PID namespace ではなく CRI の PID namespace に入ります。
initial UID map の確認後、socket の kernel SO_PEERCRED による root UID/GID、pidfd で固定した生存 peer、PID/User namespace の一致を検証します。
Sysbox mgr/fs と runc も、この CRI PID namespace を共有する必要があります。
system-containerd socket と host filesystem の変更は不要です。
[独立した socket-peer spike](test-evidence/issue-19-cri-peer-spike.json) では、実験用 VM で root credential と PID/User namespace の一致を確認しました。
最終 Python launcher と pidfd lifecycle の検査は、この spike の対象外です。
結果の `namespace_context: "cri"` は、検証した CRI socket peer に結び付いた参照点の名称です。この値だけで初期ホスト PID namespace との分離を実測したとは主張しません。分離の実測は native 証跡の独立した node 側 namespace capture に記録します。

公開経路では、公開完了済み release の `test-images.lock.json` を取得して同じ renderer に渡します。
namespace、probe、launcher だけを作成し、bootstrap や import は不要です。
image は正確な `image@sha256` と `IfNotPresent` を使います。
readiness 後の lock 転送、検証、結果取得は英語節の同じ command を使います。
公開と匿名確認が成功する前は、この公開 lock はありません。

probe は UID/GID 1001、`runAsNonRoot: true`、`allowPrivilegeEscalation: false`、capability の `drop: [ALL]` を指定します。
Kubernetes の `seccompProfile: Unconfined` は外側の profile だけに適用します。
Sysbox の production filter は保持し、独立した process 検査で `Seccomp: 2`、`CapEff: 0`、`NoNewPrivs: 1` を要求します。

image build は固定 builder の static `tools/ctr` と artifact lock も出力します。
manifest に、既存の公開 BusyBox digest を使う一時 bootstrap Pod を含めます。
initial-user root と CRI socket へのアクセスを持ち、BusyBox の file transport と hash 機能で今回ビルドした ctr と OCI archive を転送、照合してから import します。
通常の SSH/shell、事前の node shell、package 導入、registry は不要です。
bootstrap の socket アクセスと一時 image import も操作承認に含めます。
workstation の Docker へ load するだけでは Talos の CRI に入りません。
英語節に転送、hash 照合、import、manifest digest の確認を含む実行 command を示します。

英語節の `scripts/proc_transfer_operator.py` で非公開 manifest を生成します。
固有 namespace、公開 bootstrap、専用 probe、trusted launcher を含みます。後二つの imagePullPolicy は `Never`、出力ファイルは mode 0600 です。
承認後、明示した kubeconfig/context で create と readiness 確認を行います。
生成した test image lock を launcher に転送し、専用 probe の container ID と token を渡して、収録した build metadata と照合します。
成功時も失敗時も、最後に固有 namespace だけを削除します。
英語節に実行 command と結果の取得手順を示します。

launcher は無関係な workload を拒否し、専用 probe を pidfd で固定します。
UID/GID map、import 済み OCI digest、実 probe image と bwrap/Python/compiler/nsenter/unshare（util-linux）/ip（iproute2）の hash、全検証 artifact の hash、導入した本番実行ファイルのハッシュと所有権、実 fs backend の `/proc/BACKEND/exe` hash、helper の環境変数と path と所有権、initial User namespace と CRI PID namespace を照合します。
CRI の config-ID alias を含む実 container image が、固定 manifest digest を指すことも確認します。
各 exec は launcher Pod の `/tmp` に mode 0700 の private directory を一つ作り、`TMPDIR` は使いません。
固定 ctr に `--fifo-dir=/proc/OWN_PYTHON_PID/root/ABSOLUTE_PRIVATE_DIRECTORY`（`root` の後に private directory の絶対 path を続ける）を指定します。
hostPID と実行中の wrapper process により、client と CRI daemon/shim が同じ FIFO inode を参照できます。
Pod 内だけの `/tmp` path では daemon から参照できません。
wrapper は directory の同一性と mode を照合し、1～600 秒の実行期限まで保持します。
例外や中断時には固有 exec ID だけを15秒以内の期限で削除を試み、その後に directory を回収します。
削除失敗は成功とせず、所有 namespace の cleanup を要求します。
host containerd mount は read-only のままです。

実経路は UID/GID 1001 の ctr task exec で production filter を維持し、元の bwrap、PID/User/seccomp、mask/read-only/detach、再帰的 read-only procfs、既存 `/sys` bind、実非 leader の二条件、500 回の並行 mount と回収を検査します。
500 回の stress exec には 300 秒の期限と、期限付きの後始末時間を設けます。
中断時は固有 exec ID の server process だけを force-delete します。
失敗や timeout で cleanup の合格を記録せず、専用 namespace の削除は別の操作として残します。
helper の引数は外側 User namespace の UID/GID 1001 を維持し、host に mapped された ID は process credential の照合だけに使います。
次に、後述の sysfs 実経路、proc 拒否4モード、sysfs 拒否7モード、各 filesystem の leader/nonleader 全32 checkpoint を検査します。
この直接検査だけは、独自 listener のため trusted nsenter を使い、service や既存 process の filter を変更しません。
各 fixture は自身の FD と固有 actor を回収します。
最後に containerd の独立した process inventory が idle probe だけであることを要求します。
`namespace_cleanup` は運用者による削除まで未実施のままです。

capability/API の不足、版や hash の不一致、observer failure、timeout は検査失敗です。
生ログと識別子は非公開に保ち、公開するのは安全に整えた result JSON と、別途記録する namespace 削除の結果だけです。cache の後始末も承認された場合は、probe/launcher Pod の削除後、bootstrap ctr で今回の local_tag だけを削除してから namespace を削除します。node image store 全体の prune は行いません。

### 検証結果の範囲

対象は amd64／ARM64 Talos 1.14.8/kernel 6.18.67-talos（ARM64 の動作検証は UNRUN）、Sysbox 0.7.2 の standard／VMware installer です。
過去の v0.3.1 proc／保護／既存 sys bind と補助 runtime の成功は baseline です。
UID1001 bwrap の新規 sysfs は、共有／新規 Network × RW／RO の4条件で EPERM でした。
別の直接 unshare 診断は bind 対照も EINVAL となった別経路です。
過去の成果物、上流 arm64、PoC の結果を今回の実 Talos 成功とは扱いません。

継承した v0.4.0 の公式 oracle は、新規 nested mount の成功後、通常属性 `bonding_masters` で停止しました。
その後の診断用補正では amd64 Talos 1.12.6／VMware で sysfs 10 subcase、全体実行と lifecycle 4再実行にわたる proc／sysfs 79種類、補助 runtime 7検査が成功しました。
この変更には診断用 fixture を収録せず、その結果を変更後の正式成果物の検証には使いません。
この結果は更新後の installer と probe には適用できません。

変更していない v0.4.1 の実 Talos 公式 suite は、元の proc／bwrap／保護検査と新規 sysfs 8条件に成功した後、interleave で FAILED となりました。
継承した native class/net を新しく入った Network と比較したためで、後続検査は UNRUN でした。
別の診断では、要求ごとの virtual-net FUSE view が独立 observer と一致しました。
この診断と上流 static 検査の成功は継承した参考情報であり、新成果物の実機検証の成功を示しません。

マウントヘルパーのソース契約は `proc-sysfs-transfer-v1-thread-pidfd` のままです。本番メタデータ、検証用成果物、イメージロックのプロファイルは `sysbox-compat-v1` に更新します。`sysbox-fs` と `sysbox-runc` の埋め込みコミットには `+sysbox-compat.REVISION12` が付きます。両バイナリとヘルパーの SHA-256 はビルドメタデータの `sysbox_compat` に記録します。同じ入出力から生成した installer と probe を組み合わせます。

merge 前には、focused 下流検査、固定 builder の選択上流検査、両 installer／probe／対応ソース、offline release asset 検査、最新 head の Test CI（native amd64／ARM64 の静的検査、ユニットテスト、ビルド）を別々に記録します。
compile／unit test の成功だけでは mount 動作を証明しません。
FAILED、条件付き skip、UNRUN を区別し、完全ビルドと CI は focused な編集／検査段階から分離します。
Talos-in-Docker は Test の workflow_dispatch で `run_runtime=true`（既定 false）を指定した場合だけ実行し、PR では起動しません。
別途実施しない限り UNRUN と記録し、今回の ARM64 動作検証も UNRUN です。
native ビルド内の kernel／seccomp ユニット検査と helper 検査は両アーキテクチャで同じ条件を維持します。

変更後の正式 release の公開と匿名 pull は、公開まで UNRUN です。
Issue #19 では、更新前のバイナリを対象に、使い捨て amd64 sandbox での導入、再起動、実動作検証が承認されました。
[限定的な spike](test-evidence/issue-19-spike.json) は診断の参考情報であり、最終ビルドの検証結果ではありません。
Issue #19 のローカル Standard amd64 installer／probe の組では、最終 Python launcher と proc/sysfs 79項目が成功しました。[安全に整えた結果](test-evidence/issue-19-native-proc.json) と [実測証跡](test-evidence/issue-19-native.json) に、producer の source／binary／supervisor hash、導入済みファイルの照合、CRI namespace、spike 設定除去後の新規登録と後始末を記録しています。既存 sandbox の設定初期化であり、OS の新規インストールではありません。probe 後に mgr/fs を再起動し、Docker／privileged child／kind／Helm／DNS／通常 Pod の検査も成功しました。extension service に Talos の health probe はなく表示は `?` です。Running と後続の runtime 成功を根拠とし、health probe の成功とは扱いません。
使い捨て fixture の環境がなければ、前提条件を理由として UNRUN と記録し、省略や成功扱いをしません。

### sysfs の前提と実行経路

sysfs 有効時には、登録済み `/sys` root／保護 snapshot、要求元の読み取り可能な mountinfo、生存する所有 requester thread、登録済み outer container root 内の実ディレクトリ `/tmp` が必要です。
不足する minimal OCI root は未対応で、fail closed になります。
source root、共有／child 所有 Network、RO／security floor／mask の継承、detach／remount 拒否、mapped-root／非 leader の上流 policy を保持します。
検査のために保護を解除したり host filesystem を変えたりしません。

既存 operator renderer は manifest と launcher command template を含む `operation.json` を生成します。
英語節の `launcher.py` command は production ctr exec から `sysfs_runtime.py` を実行し、outer UID/GID1001、CapEff0、NNP1、Sysbox seccomp mode2 を維持します。
変更していない上流 `thread-sysfs` で元の bwrap の共有／新規 Network × RW／RO を検査し、4条件を `unshare --user --map-root-user` でも繰り返します。
続いて所有 child Network で `sysfs-interleave.py`、capable direct-child root として、自身で新規 Network を作成して所有を証明する `sysfs-write-policy.py` を実行します。
新規 `sysfs-network.py` mount は `check_fresh_network()` で `/sys/class/net` と `/sys/devices/virtual/net` の両方を検査します。
継承 interleave と dentry の absent-interface 段階は `check_fuse_network()` で要求元 Network に従う `/sys/devices/virtual/net` の FUSE view だけを検査します。
native class/net は mount 時の Network を保持するため、新しい observer とは比較しません。
interleave の親での priming、2個の child Network、共有 FD の継続／rewind、raw／高水準一覧、metadata、negative lookup を維持します。
write-policy は保護された FUSE virtual-net の target だけを検査します。
共有 oracle は observer の Network 内の rtnetlink から、期待する interface 名、ifindex、MTU を独立に取得します。
追加の既定 interface と、独立した interface 集合に含まれない正確な通常属性 `bonding_masters` を許容し、未知項目、不正な型／metadata、他 Network の名前、observer エラーは失敗にします。
hardware 固有の一覧や任意属性の存在は前提にしません。
write-policy は書き込み open 前に Network 所有を証明し、nobody 所有、書き込み拒否、MTU 不変を要求します。
thread fixture は TID／leader の分離、別 observer の metadata／一覧／source identity、leader interface の不変を要求します。
interleave は上流の cookie 契約を保持します。Network／一覧変更後の非0 offset 継続は未定義（空／途中終了／EIO を許容）ですが、別 Network の名前を漏らさず、rewind 後は現一覧との完全一致を要求します。
Lookup／Getattr／Readlink、真の不在、backing symlink 拒否、取得エラーの assertion を保持し、選択 Go 検査が inode identity／fresh attribute／error／READDIR dispatch を確認します。

直接 helper 拒否／checkpoint だけは trusted nsenter で所有 sandbox に入ります。
検査専用 helper は validation にだけ収録し、production rootfs や稼働 backend の設定へ入れません。
次の前提不足を `result.unrun` に別々に記録します。

- failure injection：別承認の使い捨て Sysbox daemon が必要です。検査専用 `sysfs-failure-helper` はbackend の本番 helper `/sysfs-mount-helper` と、caller／helper から同じ file に見える task switch `/tmp/issue5-failure-switch` 向けにコンパイルします。`python3 /opt/proc-transfer/runtime/sysfs-failures.py /tmp/issue5-failure-switch` と引数 `2`、`20` の各回を実行し、EIO／ENOENT／ENOTDIR の setup failure に対する raw getdents／高水準一覧の EIO と失敗 target 不変を要求します。稼働 consumer daemon は再設定しません。環境がなければ「separate failure-helper daemon unavailable」を理由に UNRUN とします。
- 完全 policy／dentry：非既定 mask、RO path、入れ子保護 mount を登録前に設定した使い捨てコンテナが必要です。`lo/ifalias` mask と `lo/statistics` の RO self-bind を含め、daemon は変更しません。その環境で thread-sysfs の4条件と、独自 Mount namespace の capable mapped direct-child observer から `python3 /opt/proc-transfer/runtime/sysfs-dentry-protection.py` を実行します。source identity／mount ID／floor、保護 dentry、不在／拒否 lookup、detach／remount 拒否を要求します。本番 helper 経路では `--failure-switch` を付けません。環境がなければ「pre-registration protective container unavailable」を理由に UNRUN とします。
- outer mapped-root write policy：別途登録した mapped-root の使い捨てコンテナと、script 自身が新規 Network を作成して所有を証明できる環境が必要です。outer UID0 と capable direct-child root で `sysfs-write-policy.py` を実行し、nobody 所有、書き込み拒否、MTU 不変を要求します。既定 UID1001 probe は後者だけを検査します。登録済み root コンテナがなければ、その理由で UNRUN とします。

### 正式リリース後の実 Talos チェックリスト

変更後の正式成果物について以下はすべて UNRUN です。
release と具体的操作の承認後にだけ実施し、正式 digest／profile と安全に整えた証跡に各結果を対応させます。

1. source 先行公開、bazil BSD を含む全 license／notice、source／archive／config identity、immutable tag、匿名 manifest／全 blob、各 asset の 2 GiB 未満を照合します。
2. standard／VMware installer と probe の正確な digest、対象、保守／rollback 手順を承認します。必要な extension、workload、PVC、RuntimeClass を保持し、承認した導入／reboot 後に fs／runc と両マウントヘルパーの root 所有、モード0755、ハッシュ、埋め込み identity、両 helper env、実 backend exe／namespace、readiness、所有 restart／recovery を照合します。
3. 専用 probe／launcher を生成し、host mount が read-only `/usr/local` と `/run/containerd` だけであること、元の UID/GID1001／CapEff0／NNP1／production seccomp、image／tool／oracle hash を確認します。英語節の launcher command を実行し、生ログは非公開に保ちます。
4. 元の proc bwrap／保護／sys-bind／非 leader／stress、新規 sysfs の共有／新規 Network × RW／RO、mapped-root／非 leader、floor／mask／RO 継承、remount／move／detach 拒否、新規 mount の両 view と継承 FUSE 専用 interleave／dentry／write-policy、FUSE netlink／一覧／metadata／offset／rewind／identity／error、全 proc／sysfs 拒否／lifecycle と所有 cleanup の成功を要求します。
5. 上記3分類の別環境 fixture を実行し、環境がなければ分類ごとの UNRUN 理由を記録します。failure helper は稼働 consumer に使いません。完全 policy／dentry は daemon を変更せず登録前の保護設定を使います。任意の dentry failure injection は別の failure-helper daemon だけで行います。
6. direct Docker、privileged child、kind Ready、Helm rollout、Service DNS/TCP、child／identity の再作成、default runtime を別の補助検査として実行し、workload／PVC／RuntimeClass の保持を確認します。
7. idle probe だけが残ること、private FIFO／actor／helper の回収を独立して確認し、所有 namespace と、承認があれば正確な一時 image だけを削除します。namespace cleanup は別記録とし、無関係な resource を prune しません。PASS／FAIL／UNRUN、前提、制約を私的識別子なしで公開します。
