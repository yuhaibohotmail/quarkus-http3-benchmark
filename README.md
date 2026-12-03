# Quarkus HTTP/3 benchmark

This benchmark compares HTTP/1.1, HTTP/2, and HTTP/3 with TLS 1.3 and a fixed 1 KiB response. It includes a Go comparison server, a Go load generator, Quarkus Reactive Routes and Quarkus REST handlers, a QUIC send-batching experiment, and Linux CPU, RSS, and UDP socket sampling utilities. The load generator verifies the negotiated protocol, TLS version, status, body, and end of stream.

The benchmark used Quarkus 4.0.1, Vert.x 5.2.3, Netty 4.2.20.Final, Go 1.27.1, quic-go 0.60.0, and JDK 25.0.4. The Native Image builds used Mandrel 25.0.4.1. The small LAN workloads use reused connections and measure steady-state requests. The `diagnose` command measures connection establishment separately.

## Start the servers

Use an x86-64 Linux server and a separate load generator on the same network. Use two generators for high throughput cases. Build with Go 1.27.1, Maven, and JDK 25. The Quarkus build uses the Linux x86-64 QUIC dependency. Open TCP and UDP on the selected ports only to your load generators. Run the example commands from the repository root.

```sh
go build -trimpath -o httpbench .
mvn -B -f quarkus/pom.xml package

# Set this to the server's IPv4 address on your test network.
SERVER_IP=192.0.2.10
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 2 \
  -subj '/CN=HTTP Benchmark' -addext "subjectAltName=IP:$SERVER_IP" \
  -keyout bench.key -out bench.crt

./httpbench serve -listen "$SERVER_IP:28443"
```

In a second terminal on the server, start the Quarkus worker-pool build. Replace the documentation IP with your server address.

```sh
SERVER_IP=192.0.2.10
java -Dquarkus.http.host="$SERVER_IP" -Dquarkus.http.ssl-port=28444 \
  -jar quarkus/target/quarkus-app/quarkus-run.jar
```

Build a separate Quarkus artifact for REST virtual threads using `mvn -B -f quarkus/pom.xml package -Dquarkus.rest.blocking.signatures.execution.mode=virtual-thread`. Start that artifact with `-Dbench.expect-virtual=true` before `-jar`. This tells the benchmark handler to verify it is on a virtual thread. The other routes below also verify their execution mode. Rebuild or keep copies of each packaged `quarkus-app` before switching build-time options.

| Handler | Immediate response | Wait 20 ms |
|---|---|---|
| Go | `/fast` | `/wait20` |
| Quarkus Reactive Routes | `/fast` | `/wait20` |
| Quarkus Reactive Routes on virtual threads | `/fast-vt` | `/wait20-vt` |
| Quarkus REST synchronous signature | `/rest/fast` | `/rest/wait20` |
| Quarkus REST `Uni` | `/rest/fast-uni` | `/rest/wait20-uni` |

The deferred-write diagnostic routes are `/fast-loop-scheduled` and `/fast-vt-write-on-loop`.

## Measure and profile

Copy `bench.crt` and a build of `httpbench` for the load generator's OS and architecture to that machine. Keep the TLS private key on the server. Run each target with the same client settings and alternate target order when repeating measurements.

```sh
SERVER_IP=192.0.2.10
./httpbench load -protocol h3 -url "https://$SERVER_IP:28443/fast" -ca bench.crt \
  -connections 64 -streams 8 -preconnect-batch 16 -warmup 6s -duration 24s
./httpbench load -protocol h3 -url "https://$SERVER_IP:28444/rest/fast-uni" -ca bench.crt \
  -connections 64 -streams 8 -preconnect-batch 16 -warmup 6s -duration 24s

# Handshake, first request, then load over the same established connections.
./httpbench diagnose -url "https://$SERVER_IP:28444/rest/fast" -ca bench.crt \
  -connections 512 -handshake-batch 16 -prime-batch 16
```

Use `-protocol h1` or `-protocol h2` for those TLS protocols. Use one stream per connection for HTTP/1.1. For a dual-generator run, synchronize host clocks and give both clients the same future epoch millisecond timestamp via `-measure-at-ms`, with half the total connections on each client. This mode also prints the latency histogram. Add successes across clients, divide by the actual combined timing window, and merge their histograms before computing P99. Exclude a run if either client reports errors. Use `-cpu-profile FILE` to capture Go load-generator CPU samples. For server profiles, start Go with `-profile-listen 127.0.0.1:29640` and collect `/debug/pprof/profile?seconds=12` from server loopback. Use async-profiler and JFR on the Quarkus JVM.

On the Linux server, create a text file with one `PID PORT` pair per monitored service and run the following in separate terminals. Replace `eth0` with the test interface. `capacity-sample.py` records process CPU, per-thread and host counters, and interface traffic. `memory.sh` captures process RSS. `udp-monitor.sh` requires GNU awk and records UDP socket drops, receive queue bytes, and socket counts by port.

```sh
python3 capacity-sample.py eth0 pids.txt > server-cpu.jsonl
bash memory.sh pids.txt > server-memory.tsv
bash udp-monitor.sh 28443 28444 > udp-samples.tsv
ss -ulnm
```

## QUIC distribution and UDP receive buffers

Pass `-Dbench.quic-load-balanced=true` to the Quarkus process to activate the Vert.x QUIC load-balancing path. Inspect UDP socket settings with `ss -ulnm`. The benchmark-specific socket interposer applies an effective 8 MiB receive buffer only to UDP sockets bound to `HTTPBENCH_UDP_PORT`. It uses Linux `SO_RCVBUFFORCE`, which requires `CAP_NET_ADMIN`. Use the interposer only in a dedicated benchmark environment. You can also use your environment's socket tuning facilities and verify the effective size with `ss`.

```sh
cc -O2 -Wall -Wextra -Werror -fPIC -shared -o test-udp-rcvbuf.so test-udp-rcvbuf.c -ldl
# Add these environment variables to your benchmark service invocation.
export HTTPBENCH_UDP_PORT=28444
export LD_PRELOAD="$PWD/test-udp-rcvbuf.so"
# Use this additional check when QUIC load balancing is enabled.
export HTTPBENCH_REQUIRE_REUSEPORT=1
```

## Rebuild the experimental Netty JAR

Start with a packaged Quarkus JVM build containing the stock Netty JAR. The script recompiles two Netty classes against the exact packaged dependencies and writes the patched JAR to a separate path. It leaves the packaged JAR untouched. The [two-file Netty patch](patches/netty-4.2.20-quic-vt-batch.patch) shows the source changes. Upstream attribution and license files are in `patches/`.

```sh
mvn -B -f quarkus/pom.xml dependency:get -Dartifact=io.netty:netty-codec-classes-quic:4.2.20.Final:jar:sources
mvn -B -f quarkus/pom.xml dependency:get -Dartifact=org.jetbrains:annotations:26.1.0
python3 build-quic-send-batch.py quarkus/target/quarkus-app patched-netty.jar

netty_jar=quarkus/target/quarkus-app/lib/main/io.netty.netty-codec-classes-quic-4.2.20.Final.jar
cp "$netty_jar" stock-netty.jar
cp patched-netty.jar "$netty_jar"
```

Start the same packaged JVM artifact twice, with `-Dbench.quic.batch-stream-send=false` and `-Dbench.quic.batch-stream-send=true`. Keep QUIC balancing, the UDP receive buffer, and the handler mode fixed. For the default REST worker pool and `Uni` comparison, use a build with the default REST execution mode and start both arms with `-Dbench.expect-virtual=false`. For each arm, test `/rest/fast` and `/rest/fast-uni` with `64 × 8`, then `/rest/wait20` and `/rest/wait20-uni` with `512 × 1`. Split the connections across two generators, warm up for 3 seconds, and measure for 8 seconds. Alternate the arm order and keep only pairs in which both runs pass validation. For the earlier virtual-thread comparison, use `/fast-vt`, `/rest/fast` in the REST VT build, and `/rest/wait20`.

Restore `stock-netty.jar` before running the stock transport comparison. Treat the patch as an experiment. Its batching behavior still needs validation for long streams, flow control, cancellation, and shutdown.

## JVM, Native Image, and Vert.x transport

Test each transport against the same application source and stock Netty. Leave the default Vert.x NIO transport for the first build. To require epoll, add `-Pbench-native-transports -Dquarkus.vertx.native-transport=required -Dquarkus.vertx.native-transport-type=epoll` to the Maven build. Select `io-uring` in place of `epoll` to evaluate it on a supported host. Check the startup log for the exact transport and run a short `h3` load before recording data.

On a builder with Mandrel JDK 25 on `PATH`, add `-Dquarkus.native.enabled=true` to create `quarkus/target/quarkus-httpbench-1.0.0-runner`. Run it on a compatible Linux host with the same runtime properties for TLS, execution mode, and QUIC balancing as the JVM. The original native test used the same UBI 9 runtime image for all four combinations, an IPv4 stack, and the app's included JNI registration. The original host returned `EINVAL` when Netty tried to create its io_uring event-loop ring. A successful HTTP/3 probe is the inclusion criterion for a performance run.

## Article figures

The selected aggregate readings in [`figures/data.json`](figures/data.json) cover the expanded protocol baseline, the tuned HTTP/3 matrix, the two paired Netty batching experiments, and the focused JVM and Native Image comparison. The native figure labels the Go reference from the earlier two-generator matrix. Regenerate the charts with `python3 -m pip install matplotlib` and `python3 figures/render.py`. The figure captions give the load shape and measurement cohort.

### Uniform A–E benchmark

For the article matrix, use the same two load generators, split connections evenly, preconnect in groups of 16, warm up for 2 seconds, and measure for 4 seconds. Repeat each cell twice, alternating handler order. Run Go with its standard garbage collector setting as a reference in each phase. Test Reactive Routes, REST worker pool, REST `Uni`, and REST virtual threads against that same load.

| Stage | Quarkus configuration change |
|---|---|
| A | Stock Netty, default UDP buffer, QUIC balancing off |
| B | Set the effective receive buffer to 8 MiB on each Quarkus UDP socket |
| C | Enable QUIC load balancing and keep 8 MiB buffers |
| D | Use the experimental JAR with `-Dbench.quic.batch-stream-send=false` |
| E | Use the same JAR with `-Dbench.quic.batch-stream-send=true` |

Test HTTP/3 in all five stages at `128 × 1` immediate, `64 × 8` immediate, and `512 × 1` with a 20 ms wait. Test HTTP/1.1 and HTTP/2 at stages A and E with the same shapes where supported. Use one stream per connection for HTTP/1.1. Record the actual socket buffers, verify the protocol and complete body, and retain failed rounds. The unified aggregate and figure generator are [`figures/aligned-data.json`](figures/aligned-data.json) and [`figures/render-aligned.py`](figures/render-aligned.py).

For a timing recheck, set `-warmup-gap 3s` on both clients and allow those extra three seconds when choosing the shared future `-measure-at-ms` time. This interval gives already-started warmup requests time to finish before the timed window.
