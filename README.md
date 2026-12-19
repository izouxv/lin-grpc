# lin-tls

Package `tls` for Lin 0.16.1. TLS 1.2 and 1.3 clients and servers use OpenSSL 3 memory BIOs over `std.net.TcpStream`. Network addressing follows Lin's IPv4 resolver.

## Runtime dependencies

| Target | OpenSSL 3 shared libraries |
| --- | --- |
| Apple Silicon macOS | `brew install openssl@3` under `/opt/homebrew` |
| Linux x86_64 or ARM64 (glibc) | `libssl.so.3` and `libcrypto.so.3` |
| Windows x64 | `libssl-3-x64.dll` and `libcrypto-3-x64.dll` from the same distribution beside the executable |

## Usage

```lin
import tls

fun Fetch() -> String ! String {
    let conn = try tls.Connect("example.com", 443, "", ["http/1.1"])
    defer { conn.Close() }
    _ = try conn.Write("GET / HTTP/1.1\r\nHost: example.com\r\nConnection: close\r\n\r\n")
    // Return just the first chunk.
    conn.Read(4096)
}
```

- `tls.Connect(host, port, caFile, alpn)` verifies the certificate chain and DNS name or IPv4 address. DNS names also send SNI. Supply a PEM CA file or use `""` for OpenSSL's default trust paths. These can differ from the OS trust store.
- `tls.Accept(tcp, certFile, keyFile, alpn)` takes ownership of an accepted TCP stream even on failure. Supply a PEM certificate chain and matching unencrypted PEM key. Do not reuse or close the original TCP stream.
- Both return `tls.Stream ! String`. Pass an empty list to disable ALPN. If both sides offer protocols, the server selects its first match or rejects the handshake. `NegotiatedProtocol()` returns the selected name or `""`.
- Serialize operations on each stream. `Write(data)` sends the complete binary string or reports an error. `Read(max)` returns up to 16 KiB per call. With positive `max`, an empty result means TLS close_notify. Abrupt TCP EOF is an error.
- Always call `Close()`. It attempts close_notify and releases the connection. Copies share the same state.

## Tests

Run from the project root with Lin and Python 3. Use an isolated test certificate valid for IP 127.0.0.1, invalid for localhost, and untrusted by default. The certificate file doubles as the test trust anchor. Keep the key outside the repository.

```sh
lin check . --deny-warnings
lin test . --no-cache
lin build tests/peer.lin -o peer
python3 tests/interop.py ./peer /path/to/test-cert.pem /path/to/test-key.pem
```

On Windows use `peer.exe` and pass its path to Python. The loopback tests check both roles and versions, binary data spanning records, ALPN, SNI, trust errors, identity mismatch and shutdown.

## HTTP/2 and unary gRPC

Import `tls.http2` or `tls.grpc` when needed. These modules also require nghttp2. Install `libnghttp2` with Homebrew on Apple Silicon, `libnghttp2.so.14` on Linux or `libnghttp2-14.dll` on Windows x64.

- `http2.Request(host, port, caFile, method, path, contentType, body)` returns `std.http.Response ! String`. It opens one verified h2 connection per GET or POST. Headers and trailers share a lowercase last-value map. Responses are buffered with limits of 64 KiB of header list size and 16 MiB of body.
- `grpc.Unary(host, port, caFile, "/demo.Echo/Say", encodedMessage)` accepts and returns serialized protobuf bytes. It requires one uncompressed response and a successful gRPC status. Streaming RPCs, server bindings and connection pooling are outside this client implementation.

### protoc-gen-lin

The plugin consumes a standard CodeGeneratorRequest. It needs Python 3 and the Python `protobuf` package on the build host. With `protoc-gen-lin` on PATH, omit the explicit `--plugin` flag. Use a fresh output directory for each Lin module, passing its schemas together in one invocation.

```sh
mkdir -p src/testpb
protoc -Itests/proto --plugin=protoc-gen-lin=tools/protoc-gen-lin --lin_out=src/testpb echo.proto
lin build tests/grpc_peer.lin -o grpcpeer
```

This generates `Ping`, `Pong`, `Encode`, `Decode` and the typed `Echo_Say` client used by [the example](tests/grpc_peer.lin). Use standalone proto3 schemas with distinct, Lin-compatible message and field names. Supported singular fields are string, bytes, bool, int32, int64, uint32 and uint64. Both string and bytes map to Lin String. The generator rejects imports, enums, nested messages, repeated fields, maps, oneof, explicit optional fields, other scalar types and streaming RPCs.

### Interoperability checks

With the same test certificate and key as above, Node.js, and Python packages `grpcio` and `grpcio-tools`, run the following after generation.

```sh
lin test src/grpc --no-cache
lin build tests/http2_peer.lin -o h2peer
node tests/http2.mjs ./h2peer /path/to/test-cert.pem /path/to/test-key.pem
mkdir -p .lin/py
python3 -m grpc_tools.protoc -Itests/proto --python_out=.lin/py --grpc_python_out=.lin/py echo.proto
PYTHONPATH=.lin/py python3 tests/grpc_test.py ./grpcpeer /path/to/test-cert.pem /path/to/test-key.pem
```
