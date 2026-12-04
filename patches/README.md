# Optional HTTP/3 patches

The Netty codec batches writes on QUIC connections. Use it in a service that terminates HTTP/3. If an edge proxy terminates QUIC and forwards HTTP/2, the backend uses TCP. Enabling HTTPS does not select either artifact in this project.

## Build the Netty codec

Run from the repository root with JDK 25, Maven and Python 3. Start from a stock fast-jar so the two changed classes compile against the application's exact dependencies.

```sh
mvn -B -f quarkus/pom.xml package
mvn -B dependency:get -Dartifact=io.netty:netty-codec-classes-quic:4.2.20.Final:jar:sources
mvn -B dependency:get -Dartifact=org.jetbrains:annotations:26.1.0
python3 patches/build-quic-send-batch.py quarkus/target/quarkus-app patches/target/patched-netty.jar --install
mvn -B -f quarkus/pom.xml -Pbench-quic-patch package
```

On Linux, `make -C patches install-netty` runs the same Python command. Pass `QUARKUS_APP=/path/to/quarkus-app` for another stock fast-jar. With a custom Maven repository, pass its path to the Python script with `--repository` and use the same Maven local repository for the application build.

The script checks the input codec against the upstream 4.2.20.Final JAR and installs the result in your local Maven repository under `io.netty:netty-codec-classes-quic:4.2.20.Final-httpbench.1`. The optional Maven profile selects that version of the existing artifact. A consuming service can use the same dependency management entry as the [benchmark POM](../quarkus/pom.xml) when its Netty stack matches 4.2.20.Final. Without the profile, the application uses the codec selected by the Quarkus BOM.

Batching defaults to off. Start the patched application with `-Dbench.quic.batch-stream-send=true` to opt in. For Native Image, select the profile **before** compiling the executable, for example with `mvn -B -f quarkus/pom.xml -Pbench-quic-patch package -Dquarkus.native.enabled=true` on a supported build host. The installed codec includes the Native Image runtime-initialization setting for the flag holder. The same executable accepts either switch value at startup and logs it on its first QUIC stream write. The [upstream diff](netty-4.2.20-quic-vt-batch.patch) shows the change to the send path.

## Configure the Linux UDP receive buffer

Build the [C library](test-udp-rcvbuf.c) with `make -C patches udp`. To run the buffer experiment independently of send batching, scope the environment to the application process:

```sh
HTTPBENCH_UDP_PORT=28444 HTTPBENCH_UDP_RCVBUF_MIB=8 \
  LD_PRELOAD="$PWD/patches/target/test-udp-rcvbuf.so" \
  java -jar quarkus/target/quarkus-app/quarkus-run.jar
```

| Setting | Effect |
| --- | --- |
| `HTTPBENCH_UDP_PORT` | Matches IPv4 and IPv6 datagram listeners on this port. Without a matching port, the library passes the bind through. |
| `HTTPBENCH_UDP_RCVBUF_MIB` | Target **effective** receive buffer in whole MiB, from 1 to 2047. An unset value retains the original 8 MiB benchmark setting. Set 0 to leave the socket buffer at its existing value. Invalid values fail the matching bind. |
| `HTTPBENCH_REQUIRE_REUSEPORT=1` | Checks that the listener has enabled port reuse. Leave the variable unset to skip the check. This check also works with buffer size 0. |

Linux doubles the requested buffer for accounting. With `HTTPBENCH_UDP_RCVBUF_MIB=8`, the library requests 4 MiB and `ss -ulnm` reports `rb8388608`. Setting a nonzero buffer uses `SO_RCVBUFFORCE` and requires `CAP_NET_ADMIN`. The preload library is independent of the Java artifact, works with either JVM or dynamically linked Linux native executables, and does not tune TCP sockets.

On Linux with `CAP_NET_ADMIN`, run `make -C patches check-udp` to check effective buffers on real sockets, error handling, port filtering and TCP passthrough.
