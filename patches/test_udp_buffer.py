"""Integration check for the Linux bind wrapper. Run using make check-udp."""
import errno
import os
import socket

SIZE = 'HTTPBENCH_UDP_RCVBUF_MIB'



def bind_buffer(family=socket.AF_INET, kind=socket.SOCK_DGRAM, reuse=False):
    host = '::1' if family == socket.AF_INET6 else '127.0.0.1'
    with socket.socket(family, kind) as listener:
        before = listener.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        if reuse:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        listener.bind((host, 0))
        return before, listener.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)


def expect_invalid():
    try:
        bind_buffer()
    except OSError as error:
        assert error.errno == errno.EINVAL, error
    else:
        raise AssertionError('bind unexpectedly succeeded')


def main():
    os.environ.pop('HTTPBENCH_REQUIRE_REUSEPORT', None)
    os.environ['HTTPBENCH_UDP_PORT'] = '0'  # Match bind(port=0), then let Linux assign the port.
    os.environ.pop(SIZE, None)
    assert bind_buffer()[1] == 8 * 1024**2
    for mib in (1, 8, 16):
        os.environ[SIZE] = str(mib)
        assert bind_buffer()[1] == mib * 1024**2
    if socket.has_ipv6:
        assert bind_buffer(socket.AF_INET6)[1] == 16 * 1024**2
    os.environ[SIZE] = '0'
    before, after = bind_buffer()
    assert before == after
    os.environ['HTTPBENCH_REQUIRE_REUSEPORT'] = '1'
    expect_invalid()
    before, after = bind_buffer(reuse=True)
    assert before == after
    del os.environ['HTTPBENCH_REQUIRE_REUSEPORT']
    for invalid in ('', '8M', '-1', '2048', '999999999999999999999999999'):
        os.environ[SIZE] = invalid
        expect_invalid()
    before, after = bind_buffer(kind=socket.SOCK_STREAM)
    assert before == after
    os.environ['HTTPBENCH_UDP_PORT'] = '443'
    before, after = bind_buffer()
    assert before == after
    print('UDP receive buffer, port scoping, TCP passthrough and SO_REUSEPORT checks passed.')


if __name__ == "__main__":
    main()
