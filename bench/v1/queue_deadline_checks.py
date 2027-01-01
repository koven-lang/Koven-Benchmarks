"""Check live queue rotation and expiry after a real journal restart."""
from contextlib import ExitStack
from pathlib import Path
import socket
import sys
import tempfile

from queue_persistence import request, start
from services import ephemeral, server


def rotate(sock):
    # Hold more than two initial deque capacities. A front removal and
    # another accept must not lose a buffered request or change its owner.
    with ExitStack() as scope:
        def peer():
            s = scope.enter_context(socket.create_connection(sock.getpeername(), 5))
            return s, scope.enter_context(s.makefile("rb"))

        streams = [peer() for _ in range(18)]
        reader = scope.enter_context(sock.makefile("rb"))
        for i, (conn, stream) in enumerate(streams, 1):
            body = f"item-{i}".encode()
            request(sock, reader, f"put 1 0 120 {len(body)}\r\n".encode()+body, f"INSERTED {i}".encode())
            request(conn, stream, f"reserve-job {i}".encode(), f"RESERVED {i} {len(body)}\r\n".encode()+body)
        for i, (conn, stream) in enumerate(streams, 1):
            if i % 2:
                conn.sendall(b"quit\r\n")
                if stream.read(1) != b"":
                    raise ValueError("expected connection close")
        for i in range(1, 19, 2):
            conn, stream = peer()
            body = f"item-{i}".encode()
            request(conn, stream, f"reserve-job {i}".encode(), f"RESERVED {i} {len(body)}\r\n".encode()+body)
            streams[i-1] = conn, stream
        for i, (conn, stream) in enumerate(streams, 1):
            request(sock, reader, f"delete {i}".encode(), b"NOT_FOUND")
            request(conn, stream, f"delete {i}".encode(), b"DELETED")
        request(sock, reader, b"reserve-with-timeout 0", b"TIMED_OUT")


def restart(writer, reader, folder):
    folder.mkdir()
    with start(*writer, folder) as sock, sock.makefile("rb") as stream:
        request(sock, stream, b"put 1 5 120 1\r\nx", b"INSERTED 1")
    with start(*reader, folder) as sock, sock.makefile("rb") as stream:
        sock.settimeout(12)
        request(sock, stream, b"peek-delayed", b"FOUND 1 1\r\nx")
        request(sock, stream, b"reserve-with-timeout 10", b"RESERVED 1 1\r\nx")
        request(sock, stream, b"delete 1", b"DELETED")


def check(ref, app):
    if ref.samefile(app):
        raise ValueError("expected different executables")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        port = ephemeral()
        with server([ref, "-l", "127.0.0.1", "-p", str(port)], root, port) as sock:
            rotate(sock)
        with server([app, "jobs", "--serve"], root) as sock:
            rotate(sock)
        print("18 reservations, 9 disconnects and replacements matched", flush=True)
        original, candidate = ("reference", ref), ("koven", app)
        restart(original, candidate, root/"from-c")
        restart(candidate, original, root/"from-koven")
        print("delayed journal restart both directions matched")


if __name__ == "__main__":
    check(*(Path(arg).resolve() for arg in sys.argv[1:]))
