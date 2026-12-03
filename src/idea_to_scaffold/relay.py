"""How a sandboxed check reaches the gate's containers, and nothing else on the network (R12).

A sandboxed check runs in a network namespace of its own with only loopback (`sandbox.py`), so the port a container
publishes on the lead's machine isn't there. This module carries just those ports across, in two halves joined by
a Unix socket, which is a file and so is the same file in both namespaces:

- outside, in `its` itself, a `Bridge` listens on one Unix socket for each port and passes every connection on to
  `127.0.0.1:<port>` on the lead's machine, where the container is;
- inside, before the check starts, this file is run as a program (`main`): it listens on `127.0.0.1:<port>` in the
  sandbox's namespace and passes every connection on to that port's Unix socket.

So the check connects to the address it was given (`DB_HOST`, `DB_PORT`) sandboxed or not, and in the sandbox those
ports are the only ones that answer: there is still no route to anywhere else.

`ITS_SANDBOX_FORWARD` tells the inside half what to listen on: a JSON list of `[port, socket path]`. Where the
port is already taken, the namespace is the lead's own (setup keeps the network, an oracle's program runs nested in
the check's namespace) and the port is reachable as it is, so that one is skipped. Anything else that goes wrong
ends with a non-zero exit, and the sandbox fails the check rather than run it without its database.

This file uses the standard library only, and no other module of `its`: the sandbox runs its text with `python -I
-c`, where `its` may not be importable.
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable, Mapping

VARIABLE = "ITS_SANDBOX_FORWARD"
LOOPBACK = "127.0.0.1"
CHUNK = 65536
BACKLOG = 64
CONNECT_TIMEOUT = 10.0  # seconds to reach the other side before a connection is given up

Connect = Callable[[], socket.socket]


def parse(text: object) -> list[tuple[int, str]] | None:
    """The `(port, socket path)` pairs in `ITS_SANDBOX_FORWARD`, without repeats of a port. None when it isn't a
    JSON list of such pairs: nothing is guessed from a value that is half right."""
    if not isinstance(text, str):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, list):
        return None
    routes: dict[int, str] = {}
    for entry in data:
        if not (isinstance(entry, list) and len(entry) == 2):
            return None
        port, path = entry
        if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
            return None
        if not isinstance(path, str) or not path or "\0" in path:
            return None
        routes.setdefault(port, path)
    return list(routes.items())


def pump(source: socket.socket, sink: socket.socket) -> None:
    """Copy what `source` sends to `sink` until it stops sending, then tell `sink` there is no more."""
    try:
        while True:
            data = source.recv(CHUNK)
            if not data:
                break
            sink.sendall(data)
    except OSError:
        pass
    finally:
        try:
            sink.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def join(near: socket.socket, connect: Connect) -> None:
    """Carry one connection: everything `near` sends goes to what `connect` reaches, and everything back. A far
    side that can't be reached closes `near`, as a refused connection would."""
    try:
        far = connect()
    except OSError:
        near.close()
        return
    back = threading.Thread(target=pump, args=(far, near), daemon=True)
    back.start()
    pump(near, far)
    back.join()
    near.close()
    far.close()


def serve(listener: socket.socket, connect: Connect) -> None:
    """Carry every connection `listener` takes, each on a thread of its own, until the listener is closed."""
    while True:
        try:
            near, _ = listener.accept()
        except OSError:
            return
        threading.Thread(target=join, args=(near, connect), daemon=True).start()


def to_tcp(host: str, port: int) -> Connect:
    return lambda: socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)


def to_unix(path: str) -> Connect:
    def connect() -> socket.socket:
        far = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            far.settimeout(CONNECT_TIMEOUT)
            far.connect(path)
        except OSError:
            far.close()
            raise
        return far
    return connect


def _settle(connect: Connect) -> Connect:
    """`connect`, with the time limit taken off once connected: a database may say nothing for a long while."""
    def connected() -> socket.socket:
        far = connect()
        far.settimeout(None)
        return far
    return connected


class Bridge:
    """The outside half: one Unix socket for each of `ports`, each passed on to that port on `host`."""

    def __init__(self, ports: Iterable[int], host: str = LOOPBACK) -> None:
        self.folder = tempfile.mkdtemp(prefix="its-net-")
        self.routes: list[tuple[int, str]] = []
        self._listeners: list[socket.socket] = []
        try:
            for port in dict.fromkeys(ports):
                path = os.path.join(self.folder, f"{port}.sock")
                listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self._listeners.append(listener)
                listener.bind(path)
                listener.listen(BACKLOG)
                self.routes.append((port, path))
                threading.Thread(target=serve, args=(listener, _settle(to_tcp(host, port))), daemon=True).start()
        except OSError:
            self.close()
            raise

    @property
    def variable(self) -> str:
        """What `ITS_SANDBOX_FORWARD` is set to for the checks."""
        return json.dumps([[port, path] for port, path in self.routes])

    def close(self) -> None:
        """Stop taking connections and remove the sockets. Safe to call twice."""
        for listener in self._listeners:
            try:
                listener.shutdown(socket.SHUT_RDWR)  # wakes the thread waiting in accept
            except OSError:
                pass
            listener.close()
        self._listeners = []
        shutil.rmtree(self.folder, ignore_errors=True)

    def __enter__(self) -> Bridge:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def listen(routes: Iterable[tuple[int, str]], host: str = LOOPBACK) -> list[tuple[socket.socket, str]]:
    """The inside half's listeners: `host:<port>` for each route, beside the Unix socket it passes on to. A port
    that is already taken is left out (it is reachable as it is); any other failure raises OSError."""
    listeners: list[tuple[socket.socket, str]] = []
    try:
        for port, path in routes:
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                listener.bind((host, port))
            except OSError as exc:
                listener.close()
                if exc.errno == errno.EADDRINUSE:
                    continue
                raise
            listener.listen(BACKLOG)
            listeners.append((listener, path))
    except OSError:
        for listener, _ in listeners:
            listener.close()
        raise
    return listeners


def serve_all(listeners: Iterable[tuple[socket.socket, str]]) -> None:
    """Serve every listener until each is closed."""
    threads = [threading.Thread(target=serve, args=(listener, _settle(to_unix(path))), daemon=True)
               for listener, path in listeners]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def detach() -> bool:
    """Carry on in a child process that outlives this one, with no terminal and no output. True in the child."""
    if os.fork():
        return False
    os.setsid()
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    os.close(null)
    return True


def main(environ: Mapping[str, str] | None = None) -> int:
    """The inside half, run before the check: start listening, then leave a process behind that serves. It returns
    once the ports are open, so the check never starts before its database can be reached. The process left behind
    ends with the sandbox."""
    routes = parse((os.environ if environ is None else environ).get(VARIABLE))
    if routes is None:
        return 2
    try:
        listeners = listen(routes)
    except OSError:
        return 3
    if not listeners or not detach():
        return 0
    serve_all(listeners)
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
