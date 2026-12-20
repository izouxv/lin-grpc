"""Run grpc-go's interop client against one persistent Lin server per mode."""

import os
from pathlib import Path
from queue import Queue
import re
import subprocess
import sys
from threading import Thread
import time

server, client, source, cert, key = sys.argv[1:]
script = (Path(source) / "interop" / "interop_test.sh").read_text()
cases = re.findall(r'^\s*"([a-z_]+)"', script.split("CASES=(")[1].split(")")[0], re.M)
if len(cases) != 18 or not {"orca_per_rpc", "orca_oob", "channel_soak"} <= set(cases):
    raise RuntimeError("expected the grpc-go v1.86.0 interoperability cases")

for mode in ("TLS", "h2c"):
    tls = mode == "TLS"
    env = dict(os.environ, CERT=cert if tls else "", KEY=key if tls else "")
    p = subprocess.Popen([server], env=env, stdout=subprocess.PIPE, text=True)
    try:
        ready = Queue()
        Thread(target=lambda: ready.put(p.stdout.readline().strip()), daemon=True).start()
        port = ready.get(timeout=10)
        if not port.isdigit():
            raise RuntimeError("Lin TestService failed to start")
        args = [
            client,
            "--server_host=127.0.0.1",
            "--server_port=" + port,
            '--service_config_json={"loadBalancingConfig":[{"test_backend_metrics_load_balancer":{}}]}',
        ]
        if tls:
            args += ["--use_tls", "--use_test_ca", "--ca_file=" + cert]
        for case in cases:
            subprocess.run(args + ["--test_case=" + case], timeout=45, check=True)
            # A successful client can still leave a server that dies on socket close.
            if case == "channel_soak":
                time.sleep(0.2)
            if p.poll() is not None:
                raise RuntimeError(f"server exited with {p.returncode} after {case}")
            print("PASS", mode, case, flush=True)
        print(mode, "Go -> Lin", len(cases), "passed, server alive", flush=True)
    finally:
        if p.poll() is None:
            p.terminate()
        p.wait(timeout=5)
