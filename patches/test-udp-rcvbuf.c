#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>

// Restrict the override to UDP sockets binding the configured benchmark port.
static int matches_test_socket(int fd, const struct sockaddr *address, socklen_t length) {
    if (address == NULL || length < sizeof(address->sa_family)) {
        return 0;
    }
    in_port_t port;
    if (address->sa_family == AF_INET && length >= sizeof(struct sockaddr_in)) {
        port = ((const struct sockaddr_in *)address)->sin_port;
    } else if (address->sa_family == AF_INET6 && length >= sizeof(struct sockaddr_in6)) {
        port = ((const struct sockaddr_in6 *)address)->sin6_port;
    } else {
        return 0;
    }
    const char *target = getenv("HTTPBENCH_UDP_PORT");
    if (target == NULL) {
        return 0;
    }
    char *end;
    long test_port = strtol(target, &end, 10);
    if (end == target || *end != '\0' || test_port != ntohs(port)) {
        return 0;
    }
    int type;
    socklen_t size = sizeof(type);
    return getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &size) == 0 && type == SOCK_DGRAM;
}

// Linux doubles the requested size. The setting is the effective size in MiB.
static int set_receive_buffer(int fd) {
    const char *value = getenv("HTTPBENCH_UDP_RCVBUF_MIB");
    long mib = 8;
    if (value != NULL) {
        char *end;
        errno = 0;
        mib = strtol(value, &end, 10);
        if (*value < '0' || *value > '9' || *end != '\0' || errno == ERANGE ||
                mib < 0 || mib > INT_MAX / (1024 * 1024)) {
            fprintf(stderr, "HTTPBENCH_UDP_RCVBUF_MIB must be an integer from 0 to %d\n",
                    INT_MAX / (1024 * 1024));
            errno = EINVAL;
            return -1;
        }
    }
    if (mib == 0) {
        return 0;
    }
    int requested = (int)(mib * (1024 * 1024 / 2));
    if (setsockopt(fd, SOL_SOCKET, SO_RCVBUFFORCE, &requested, sizeof(requested)) != 0) {
        perror("SO_RCVBUFFORCE for benchmark UDP socket");
        return -1;
    }
    return 0;
}

int bind(int fd, const struct sockaddr *address, socklen_t length) {
    int (*bind_socket)(int, const struct sockaddr *, socklen_t) = dlsym(RTLD_NEXT, "bind");
    if (bind_socket == NULL) {
        errno = ENOSYS;
        return -1;
    }
    if (matches_test_socket(fd, address, length)) {
        if (getenv("HTTPBENCH_REQUIRE_REUSEPORT") != NULL) {
            int enabled = 0;
            socklen_t option_length = sizeof(enabled);
            if (getsockopt(fd, SOL_SOCKET, SO_REUSEPORT, &enabled, &option_length) != 0 || !enabled) {
                fprintf(stderr, "SO_REUSEPORT is required for the benchmark UDP socket\n");
                errno = EINVAL;
                return -1;
            }
        }
        if (set_receive_buffer(fd) != 0) {
            return -1;
        }
    }
    return bind_socket(fd, address, length);
}
