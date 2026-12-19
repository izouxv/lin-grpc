"""Test a Lin gRPC executable against an independent grpcio server."""
import os
import subprocess
import sys
from concurrent import futures
from pathlib import Path

import grpc
import echo_pb2
import echo_pb2_grpc


class Echo(echo_pb2_grpc.EchoServicer):
    def Say(self, request, context):
        if request.text == "reject":
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "rejected")
        assert request.text == "你好" and request.seq == -17 and request.active
        assert request.data == b"\x00\xff" + b"z" * 70000
        return echo_pb2.Pong(text="echo " + request.text, data=request.data, seq=request.seq + 1)


peer, cert, key = sys.argv[1:]
server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
echo_pb2_grpc.add_EchoServicer_to_server(Echo(), server)
creds = grpc.ssl_server_credentials([(Path(key).read_bytes(), Path(cert).read_bytes())])
port = server.add_secure_port("127.0.0.1:0", creds)
server.start()
try:
    env = dict(os.environ, PORT=str(port), CA=cert)
    for text, code, expected in [("你好", 0, "PASS unary"), ("reject", 1, "grpc: status 3 rejected")]:
        result = subprocess.run([peer], env=dict(env, TEXT=text), text=True,
                                stdout=subprocess.PIPE, timeout=12)
        assert (result.returncode, result.stdout.strip()) == (code, expected), result
        print("PASS", text, result.stdout.strip())
finally:
    server.stop(0).wait()
