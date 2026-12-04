from argparse import ArgumentParser
import os
from os import pathsep
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import filecmp
import re
import shutil
import xml.etree.ElementTree as ET
import subprocess


PACKAGE = 'io/netty/handler/codec/quic/'
CHANNEL = 'QuicheQuicChannel'
STREAM = 'QuicheQuicStreamChannel'
ARTIFACT = 'netty-codec-classes-quic'
UPSTREAM = '4.2.20.Final'
PATCH_VERSION = UPSTREAM + '-httpbench.1'
JAR = f'{ARTIFACT}-{UPSTREAM}'


def replace_once(source, previous, updated):
    if source.count(previous) != 1:
        raise ValueError('Netty source does not match the experimental patch')
    return source.replace(previous, updated)


def patch_channel(source):
    return replace_once(source, '    void connectionSendAndFlush() {', '''    private static final boolean BATCH_STREAM_SEND = Boolean.getBoolean("bench.quic.batch-stream-send");
    private boolean streamSendPending;
    private final Runnable sendPendingStreams = () -> {
        streamSendPending = false;
        if (isActive()) {
            connectionSendAndFlush();
        }
    };

    void connectionSendAfterStreamWrite() {
        assert eventLoop().inEventLoop();
        if (!BATCH_STREAM_SEND || !isActive()) {
            connectionSendAndFlush();
        } else if (!inFireChannelReadCompleteQueue && (reantranceGuard & IN_HANDLE_WRITABLE_STREAMS) == 0
                && !streamSendPending) {
            streamSendPending = true;
            eventLoop().execute(sendPendingStreams);
        }
    }

    void connectionSendAndFlush() {''')


def patch_native_channel(source):
    # Keep the runtime property out of the image builder's initialization of Netty.
    patched = patch_channel(source)
    patched = replace_once(patched,
        '    private static final boolean BATCH_STREAM_SEND = Boolean.getBoolean("bench.quic.batch-stream-send");',
        '''    private static final class NativeBenchMode {
        private static final boolean ENABLED = readFlag();
        private static boolean readFlag() {
            boolean enabled = Boolean.getBoolean("bench.quic.batch-stream-send");
            System.err.println("native-bench-batch=" + enabled);
            return enabled;
        }
    }''')
    return replace_once(patched, 'if (!BATCH_STREAM_SEND ||', 'if (!NativeBenchMode.ENABLED ||')


def patch_stream(source):
    return replace_once(source, '''                if (sendSomething) {
                    parent.connectionSendAndFlush();
                }''', '''                if (sendSomething) {
                    parent.connectionSendAfterStreamWrite();
                }''')


def build(packaged_app, output, repository, native_runtime_switch=False):
    main = packaged_app.resolve() / 'lib/main'
    binary = main / f'io.netty.{JAR}.jar'
    upstream_dir = repository / 'io/netty' / ARTIFACT / UPSTREAM
    upstream = upstream_dir / f'{JAR}-sources.jar'
    if output.resolve() in (binary.resolve(), (upstream_dir / f'{JAR}.jar').resolve()):
        raise ValueError('Choose a separate output path for the experimental JAR')
    if not filecmp.cmp(binary, upstream_dir / f'{JAR}.jar', shallow=False):
        raise ValueError('The input must match the stock Netty JAR from the Maven repository')
    annotations = repository / 'org/jetbrains/annotations/26.1.0/annotations-26.1.0.jar'
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='quic-send-batch-', dir=output.resolve().parent) as workspace:
        work = Path(workspace)
        classes = work / 'classes'
        with ZipFile(upstream) as archive:
            channel_patch = patch_native_channel if native_runtime_switch else patch_channel
            for name, patch in ((CHANNEL, channel_patch), (STREAM, patch_stream)):
                text = archive.read(f'{PACKAGE}{name}.java').decode('utf-8')
                (work / f'{name}.java').write_text(patch(text), encoding='utf-8')
        subprocess.run(['javac', '--release', '8', '-Xlint:-options', '-proc:none', '-encoding', 'UTF-8',
                        '-cp', pathsep.join(map(str, (main / '*', annotations))), '-d', str(classes),
                        str(work / f'{CHANNEL}.java'), str(work / f'{STREAM}.java')], check=True)
        changed = {file.relative_to(classes).as_posix(): file for file in (classes / PACKAGE).glob('*.class')}
        replaced = re.compile(rf'{PACKAGE}(?:{CHANNEL}|{STREAM})(?:\$[^/]+)?\.class')
        with ZipFile(binary) as original, ZipFile(work / 'patched.jar', 'w') as patched:
            if any(name.startswith('META-INF/') and name.endswith(('.SF', '.RSA', '.DSA', '.EC')) for name in original.namelist()):
                raise ValueError('The patch builder requires an unsigned Netty JAR')
            expected = {name for name in original.namelist() if replaced.fullmatch(name)}
            additions = {f'{PACKAGE}{CHANNEL}$NativeBenchMode.class'} if native_runtime_switch else set()
            if set(changed) != expected | additions:
                raise ValueError('Compiled QUIC classes do not match the original Netty JAR')
            for entry in original.infolist():
                file = changed.get(entry.filename)
                patched.writestr(entry, file.read_bytes() if file else original.read(entry))
            for name in additions:
                patched.writestr(name, changed[name].read_bytes())

            if native_runtime_switch:
                patched.writestr('META-INF/native-image/httpbench/quic-batch/native-image.properties',
                                 'Args = --initialize-at-run-time=io.netty.handler.codec.quic.QuicheQuicChannel$NativeBenchMode\n')
        (work / 'patched.jar').replace(output)


def install_artifact(output, repository):
    # Retain the upstream dependencies and optional scopes when replacing this one codec.
    upstream_pom = repository / 'io/netty' / ARTIFACT / UPSTREAM / f'{JAR}.pom'
    ns = 'http://maven.apache.org/POM/4.0.0'
    ET.register_namespace('', ns)
    pom = ET.parse(upstream_pom)
    project = pom.getroot()
    artifact = project.find(f'{{{ns}}}artifactId')
    version = ET.Element(f'{{{ns}}}version')
    version.text = PATCH_VERSION
    project.insert(list(project).index(artifact) + 1, version)
    for dependency_version in project.findall(f'{{{ns}}}dependencies/{{{ns}}}dependency/{{{ns}}}version'):
        if dependency_version.text == '${project.version}':
            dependency_version.text = UPSTREAM
    with TemporaryDirectory(prefix='quic-maven-') as workspace:
        metadata = Path(workspace) / 'pom.xml'
        pom.write(metadata, encoding='utf-8', xml_declaration=True)
        mvn = shutil.which('mvn.cmd' if os.name == 'nt' else 'mvn')
        if not mvn:
            raise RuntimeError('Maven is required for --install')
        subprocess.run([mvn, '-B', 'org.apache.maven.plugins:maven-install-plugin:3.1.4:install-file',
                        f'-Dmaven.repo.local={repository.resolve()}', f'-Dfile={output.resolve()}',
                        f'-DpomFile={metadata}'], cwd=workspace, check=True)


if __name__ == '__main__':
    parser = ArgumentParser()
    parser.add_argument('quarkus_app', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--repository', type=Path, default=Path.home() / '.m2/repository')
    parser.add_argument('--native-runtime-switch', action='store_true',
                        help='add a runtime-initialized flag holder and log its effective value on first use')
    parser.add_argument('--install', action='store_true',
                        help=f'install the JVM and Native Image artifact locally as {PATCH_VERSION}')
    options = parser.parse_args()
    build(options.quarkus_app, options.output, options.repository, options.native_runtime_switch or options.install)
    if options.install:
        install_artifact(options.output, options.repository)
