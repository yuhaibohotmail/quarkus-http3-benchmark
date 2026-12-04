PYTHON ?= python3
QUARKUS_APP ?= ../quarkus/target/quarkus-app
JAR = target/patched-netty.jar

.PHONY: help udp netty install-netty check-udp
help:
	@echo "udp: build the Linux preload library"
	@echo "netty: build the experimental codec for JVM and Native Image"
	@echo "install-netty: build and install the experimental codec in the local Maven repository"

udp: target/test-udp-rcvbuf.so

target/test-udp-rcvbuf.so: test-udp-rcvbuf.c
	mkdir -p target
	$(CC) $(CPPFLAGS) $(CFLAGS) -O2 -Wall -Wextra -Werror -fPIC -shared $(LDFLAGS) -o $@ $< -ldl

netty:
	$(PYTHON) build-quic-send-batch.py "$(QUARKUS_APP)" $(JAR) --native-runtime-switch

install-netty:
	$(PYTHON) build-quic-send-batch.py "$(QUARKUS_APP)" $(JAR) --install

check-udp: udp
	LD_PRELOAD="$(CURDIR)/target/test-udp-rcvbuf.so" $(PYTHON) test_udp_buffer.py
