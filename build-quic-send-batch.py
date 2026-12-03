from argparse import ArgumentParser
from os import pathsep
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import re
import subprocess


PACKAGE = 'io/netty/handler/codec/quic/'
CHANNEL = 'QuicheQuicChannel'
STREAM = 'QuicheQuicStreamChannel'
JAR = 'netty-codec-classes-quic-4.2.20.Final'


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


def patch_stream(source):
    return replace_once(source, '''                if (sendSomething) {
                    parent.connectionSendAndFlush();
                }''', '''                if (sendSomething) {
                    parent.connectionSendAfterStreamWrite();
                }''')


def build(packaged_app, output, repository):
    main = packaged_app.resolve() / 'lib/main'
    binary = main / f'io.netty.{JAR}.jar'
    upstream = repository / 'io/netty/netty-codec-classes-quic/4.2.20.Final' / f'{JAR}-sources.jar'
    annotations = repository / 'org/jetbrains/annotations/26.1.0/annotations-26.1.0.jar'
    with TemporaryDirectory(prefix='quic-send-batch-') as workspace:
        work = Path(workspace)
        classes = work / 'classes'
        with ZipFile(upstream) as archive:
            for name, patch in ((CHANNEL, patch_channel), (STREAM, patch_stream)):
                text = archive.read(f'{PACKAGE}{name}.java').decode('utf-8')
                (work / f'{name}.java').write_text(patch(text), encoding='utf-8')
        subprocess.run(['javac', '--release', '8', '-Xlint:-options', '-proc:none', '-encoding', 'UTF-8',
                        '-cp', pathsep.join(map(str, (main / '*', annotations))), '-d', str(classes),
                        str(work / f'{CHANNEL}.java'), str(work / f'{STREAM}.java')], check=True)
        changed = {file.relative_to(classes).as_posix(): file for file in (classes / PACKAGE).glob('*.class')}
        replaced = re.compile(rf'{PACKAGE}(?:{CHANNEL}|{STREAM})(?:\$[^/]+)?\.class')
        with ZipFile(binary) as original, ZipFile(output, 'w') as patched:
            if any(name.startswith('META-INF/') and name.endswith(('.SF', '.RSA', '.DSA', '.EC')) for name in original.namelist()):
                raise ValueError('The patch builder requires an unsigned Netty JAR')
            expected = {name for name in original.namelist() if replaced.fullmatch(name)}
            if set(changed) != expected:
                raise ValueError('Compiled QUIC classes do not match the original Netty JAR')
            for entry in original.infolist():
                file = changed.get(entry.filename)
                patched.writestr(entry, file.read_bytes() if file else original.read(entry))


if __name__ == '__main__':
    parser = ArgumentParser()
    parser.add_argument('quarkus_app', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--repository', type=Path, default=Path.home() / '.m2/repository')
    options = parser.parse_args()
    build(options.quarkus_app, options.output, options.repository)
