import subprocess
import sys
import os
import fields_pb2 as pb

msg = pb.Numbers(
    delta=[-12, 0, 12345678],
    wide=-10000000000,
    small=-90,
    big=-12345678901,
    word=123,
    number=9876543210,
    ratio=1.5,
    value=-3.125,
    kind=pb.READY,
    flags=[True, False],
    labels=["你好", ""],
    explicit_zero=0,
    child=pb.Numbers.Sub(s="x"),
    counts={"test": 17},
)
wire = msg.SerializeToString()
out = subprocess.check_output(
    [sys.argv[1]], env=dict(os.environ, PROTO=wire.hex()), text=True
)
assert pb.Numbers.FromString(bytes.fromhex(out)) == msg
print("PASS proto3 fields")
