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

## HTTP/2 and gRPC

Import `tls.http2` or `tls.grpc` when needed. These modules also require nghttp2. Install `libnghttp2` with Homebrew on Apple Silicon, `libnghttp2.so.14` on Linux or `libnghttp2-14.dll` on Windows x64.

- `http2.Request(host, port, caFile, method, path, contentType, body)` returns `std.http.Response ! String`. It opens one verified h2 connection per GET or POST. Headers and trailers share a lowercase last-value map. Responses are buffered with limits of 64 KiB of header list size and 16 MiB of body.
- `grpc.Unary(host, port, caFile, "/demo.Echo/Say", encodedMessage)` accepts and returns serialized protobuf bytes. It requires one uncompressed response and a successful gRPC status.

### Streaming and reusable connections

The package name remains `tls` for source compatibility. Use the generated bindings or pass encoded messages directly. Both roles require verified TLS with ALPN h2 by default. Set `plain = true` explicitly on each role for cleartext prior-knowledge h2c.

```lin
import tls.grpc

pub fun Echo(conn: grpc.ClientConn, encoded: String) -> String ! grpc.Status {
    var ctx = grpc.Context.New()
    ctx.TimeoutMillis(3000)
    ctx.compress = true
    ctx.metadata.Push(.("request-id", "example"))
    conn.Invoke(ctx, "/test.Transfer/Echo", encoded)
}
```

- Create a shared `grpc.ClientConn.New(host, port, caFile)`, configure it before use and call `Close()` when finished. Append endpoints to `targets` and set `policy` to `pick_first` (default) or `round_robin`. One HTTP/2 session is reused per selected endpoint. Client interceptors run before opening each attempt.
- Create a fresh `grpc.Context.New()` per call. `metadata`, `headers` and `trailers` are lists of key and value pairs. Use lowercase keys and raw bytes for `-bin` values. Read response metadata after receiving the response. Only unary `Invoke` retries, and only for UNAVAILABLE before initial headers when `idempotent = true` and `attempts > 1`. The same deadline applies to all attempts.
- `Open(ctx, path)` returns a stream. Use `Send`, `CloseSend`, `Recv` and `Cancel`. One reader and one writer can operate concurrently. `Recv` returns `.Ok(.None)` for clean completion, distinct from an empty message. Drain the response or cancel. `One` requires exactly one message and a successful end.
- Create `grpc.Server.New(certFile, keyFile)`, register methods and interceptors before calling `Serve(listener)`. Serve owns the TCP listener. A handler returns `grpc.OK()` or `grpc.Error(code, message)`. Set headers before the first send. Server interceptors receive the stream and next handler. Call `GracefulStop()` outside a handler to stop accepting and drain active streams.
- Call `EnableHealth()` after registration to serve Check, List and Watch. `SetServing(name, bool)` updates a service. `EnableReflection()` enables v1 and v1alpha service listing and lookup by filename or generated symbol. File descriptors are supplied by generated registration functions.
- Both peers accept gzip. Set `ctx.compress = true` to compress requests. The server mirrors gzip for clients that advertise support. Each message has an independent compression history. The default receive limit is 4 MiB on both wire and decoded sizes. Set `ctx.limit` or `server.limit` in bytes. The two codec files under `src/grpc/gzip` are identical to the original pure Lin package `lin-gzip` at commit `9f62a4b`. No zlib or Go runtime is needed.

The transport supports IPv4 and a bounded receive queue per stream. A slow consumer can trigger a reset when its queue fills. Deadlines can return before an underlying system resolver or TCP connect finishes. Open streams must finish or be cancelled before shutdown completes. The scopes here exclude xDS and channelz.

See [the two-way example](tests/interop/peer.lin) for generated unary, client streaming, server streaming and bidirectional RPCs.

### protoc-gen-lin

The plugin consumes a standard CodeGeneratorRequest. It needs Python 3 and the Python `protobuf` package on the build host. With `protoc-gen-lin` on PATH, omit the explicit `--plugin` flag. Use a fresh output directory for each Lin module, passing its schemas together in one invocation.

```sh
mkdir -p src/testpb
protoc -Itests/proto --plugin=protoc-gen-lin=tools/protoc-gen-lin --lin_out=src/testpb echo.proto
lin build tests/grpc_peer.lin -o grpcpeer
```

This generates `Ping`, `Pong`, `Encode`, `Decode` and the typed `Echo_Say` client used by [the example](tests/grpc_peer.lin). Use standalone proto3 schemas with distinct, Lin-compatible message and field names. The plugin also generates a typed client and registration functions for each method. It handles proto3 numeric scalars, strings and bytes (both Lin String), bool, enums as I32, optional presence, repeated fields including packed numbers, nested messages and maps as lists of entry messages. Use self-contained schemas with distinct Lin-compatible names. Imports, explicit oneof groups and extensions are unsupported. Unknown fields are skipped on decode.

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

### grpc-go v1.86.0 interop

Use Go 1.26 or later, protoc, protoc-gen-go and protoc-gen-go-grpc for the test peer. Generate all the Lin test schemas in a single invocation in a fresh `src/testpb` directory. Set `CERT` and `KEY` to paths of a test certificate valid for 127.0.0.1 and its matching key.

```sh
mkdir -p src/testpb .lin/py
protoc -Itests/interop -Itests/proto --plugin=protoc-gen-lin=tools/protoc-gen-lin --lin_out=src/testpb rpc.proto fields.proto echo.proto
lin build tests/interop/peer.lin -o .lin/rpcpeer
(cd tests/interop && protoc --go_out=. --go_opt=module=example.org/interop --go-grpc_out=. --go-grpc_opt=module=example.org/interop rpc.proto && go build -o ../../.lin/gopeer .)
python3 tests/interop/run.py .lin/rpcpeer .lin/gopeer "$CERT" "$KEY"
python3 -m grpc_tools.protoc -Itests/interop --python_out=.lin/py fields.proto
lin build tests/interop/fields.lin -o .lin/fields
PYTHONPATH=.lin/py python3 tests/interop/fields.py .lin/fields
```
