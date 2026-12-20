"""Run Lin to Go, Go to Lin, and Lin to Lin over TLS and explicit h2c."""

from contextlib import contextmanager
import os
from queue import Queue
import socket
import subprocess
import sys
from threading import Thread

lin, go, cert, key = sys.argv[1:]


@contextmanager
def start(binary, env):
    p = subprocess.Popen([binary], env=env, stdout=subprocess.PIPE, text=True)
    try:
        result = Queue()
        Thread(
            target=lambda: result.put(p.stdout.readline().strip()), daemon=True
        ).start()
        port = result.get(timeout=10)
        assert port.isdigit(), port
        yield port
        if binary == lin:
            assert p.wait(timeout=10) == 0, "server failed to drain"
    finally:
        if p.poll() is None:
            p.terminate()
        p.wait(timeout=5)


for secure in [True, False]:
    env = dict(
        os.environ, PORT="", LIN_PEER="",
        CERT=cert if secure else "", KEY=key if secure else "",
    )
    print("Testing Lin to Go", "TLS" if secure else "h2c", flush=True)
    with start(go, env) as port, start(go, env) as other, socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        client_env = dict(
            env, PORT=port, OTHER=other, SILENT=str(silent.getsockname()[1])
        )
        subprocess.run([lin], env=client_env, timeout=30, check=True)
    print("Testing Go to Lin", "TLS" if secure else "h2c", flush=True)
    with start(lin, env) as port:
        subprocess.run([go], env=dict(env, PORT=port), timeout=25, check=True)
    print("PASS graceful stop", flush=True)

    print("Testing Lin to Lin", "TLS" if secure else "h2c", flush=True)
    with start(lin, env) as port:
        subprocess.run(
            [lin], env=dict(env, PORT=port, LIN_PEER="yes"), timeout=25, check=True
        )
    print("PASS graceful stop", flush=True)
