# lin-grpc

A gRPC client and server over HTTP/2 for Lin 0.16.1. This repository includes the TLS implementation and shares the package name `tls` with [lin-tls](https://github.com/izouxv/lin-tls). Use this repository alone for `tls.grpc` and `tls.http2`. Both modules require OpenSSL 3 and nghttp2 shared libraries.

## Current limitations

- **Transport and authentication.** Connections use IPv4 TCP. TLS clients verify the server, including its name or IP address. Mutual TLS and IPv6 are unsupported. Cleartext mode requires explicit HTTP/2 prior knowledge (h2c) on both peers. There is no HTTP/1.1 upgrade path.
- **Choosing an API.** The standalone `http2.Request` helper supports GET and POST with buffered responses up to 16 MiB. The compatibility helper `grpc.Unary` opens a new connection per call and expects one uncompressed response. Use `ClientConn.Invoke` for connection reuse, deadlines, gzip and retries. Use `ClientConn.Open` or generated clients for streaming.
- **Message size.** `ClientConn` and `Server` buffer each complete message, even in streaming RPCs. By default, both the received payload and the decoded message must fit within 4 MiB. Set `ctx.limit` for responses and `server.limit` for requests, in bytes. Increasing a limit also increases potential memory use. Gzip is the only supported compression codec.
- **Concurrency and backpressure.** Each stream supports one reader and one writer at a time. The server advertises 100 concurrent streams per connection. Incoming headers and trailers share a 64 KiB budget per stream. If another fragment or event arrives when the 512-entry receive queue is full, the stream resets. Read responses promptly or cancel the call.
- **Timeouts and shutdown.** An RPC deadline can expire while the system resolver or TCP connection attempt is still running. `GracefulStop()` has no forced shutdown timeout. An unfinished TLS handshake or a long-lived stream can delay shutdown.
- **Routing and retries.** Configure targets before use. Only `pick_first` and `round_robin` are available. Retries are off by default and apply only to explicitly idempotent unary calls that return `UNAVAILABLE` before initial response headers. Streaming calls are never replayed. xDS and channelz are unsupported.
- **Code generation.** [protoc-gen-lin](tools/protoc-gen-lin) accepts self-contained proto3 schemas. It rejects imports, explicit `oneof` groups and extensions. Maps become lists of entry messages and enums become `I32` values. Unknown fields are discarded on decode, so decoding and re-encoding can lose data from newer schemas.

On macOS and Linux the transport sets `MSG_NOSIGNAL` per write. [The send helper](src/send.lin) uses Lin 0.16.1 TCP field offsets and netpoll functions. Recheck these when upgrading Lin. Windows uses the standard TCP sender.

### Verification and availability

The [grpc-go interoperability suite](tests/interop/run.py) passed in both directions for all four RPC shapes over TLS and h2c on Apple Silicon macOS and Linux ARM64 and x86_64 containers. A separate macOS run required TLS 1.3 and verified ALPN `h2` in both directions. Windows x64 builds passed cross-compilation. Native Windows execution remains unverified.

The package has not been published to the Lin registry. This repository does not yet include a license file.

## Runtime dependencies

| Target | OpenSSL 3 shared libraries |
| --- | --- |
| Apple Silicon macOS | `brew install openssl@3` under `/opt/homebrew` |
| Linux x86_64 or ARM64 (glibc) | `libssl.so.3` and `libcrypto.so.3` |
| Windows x64 | `libssl-3-x64.dll` and `libcrypto-3-x64.dll` from the same distribution beside the executable |

## TLS stream usage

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

Use the generated bindings or pass encoded messages directly. By default, both roles require TLS with ALPN `h2`, and the client verifies the server. Set `plain = true` explicitly on each role for cleartext prior-knowledge h2c.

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

- Create a shared `grpc.ClientConn.New(host, port, caFile)`, configure it before use and call `Close()` when finished. Append endpoints to `targets` and set `policy` to `pick_first` (default) or `round_robin`. One HTTP/2 session is reused per selected endpoint. After GOAWAY, new calls use a replacement session while existing streams drain. Client interceptors run before opening each attempt.
- Create a fresh `grpc.Context.New()` per call. `metadata`, `headers` and `trailers` are lists of key and value pairs. Use lowercase keys and raw bytes for `-bin` values. Read response metadata after receiving the response. Only unary `Invoke` retries, and only for UNAVAILABLE before initial headers when `idempotent = true` and `attempts > 1`. The same deadline applies to all attempts.
- `Open(ctx, path)` returns a stream. Use `Send`, `CloseSend`, `Recv` and `Cancel`. One reader and one writer can operate concurrently. `Recv` returns `.Ok(.None)` for clean completion, distinct from an empty message. Drain the response or cancel. `One` requires exactly one message and a successful end.
- Create `grpc.Server.New(certFile, keyFile)`, register methods and interceptors before calling `Serve(listener)`. Serve owns the TCP listener. A handler returns `grpc.OK()` or `grpc.Error(code, message)`. Set headers before the first send. Server interceptors receive the stream and next handler. Call `GracefulStop()` outside a handler to stop accepting and drain active streams.
- Call `EnableHealth()` after registration to serve Check, List and Watch. `SetServing(name, bool)` updates a service. `EnableReflection()` enables v1 and v1alpha service listing and lookup by filename or generated symbol. File descriptors are supplied by generated registration functions.
- Both peers accept gzip. Set `ctx.compress = true` to compress requests. The server uses gzip for replies when the client sends `grpc-encoding: gzip` and advertises gzip support. Each message has an independent compression history. The two codec files under `src/grpc/gzip` are identical to the original pure Lin package `lin-gzip` at commit `9f62a4b`. No zlib or Go runtime is needed.
- For optional ORCA v3 server reporting, call `stream.SetORCAReport(bytes)` in a handler for a per-RPC trailer. Register `server.EnableORCA(() => current.Get())` before serving to publish out-of-band reports. Both take serialized `OrcaLoadReport` bytes. The provider must be concurrency-safe and return promptly. Subscribers receive a report immediately, then at their requested interval with a one-second minimum. Both features are opt-in and leave client balancing unchanged.

See [the three-way example](tests/interop/peer.lin) for generated unary, client streaming, server streaming and bidirectional RPCs.

### protoc-gen-lin

The plugin consumes a standard CodeGeneratorRequest. It needs Python 3 and the Python `protobuf` package on the build host. With `protoc-gen-lin` on PATH, omit the explicit `--plugin` flag. Use a fresh output directory for each Lin module, passing its schemas together in one invocation.

```sh
mkdir -p src/testpb
protoc -Itests/proto --plugin=protoc-gen-lin=tools/protoc-gen-lin --lin_out=src/testpb echo.proto
lin build tests/grpc_peer.lin -o grpcpeer
```

This generates `Ping`, `Pong`, `Encode`, `Decode` and the typed `Echo_Say` client used by [the example](tests/grpc_peer.lin). Use standalone proto3 schemas with distinct, Lin-compatible message and field names. The plugin also generates a typed client and registration functions for each method. It handles proto3 numeric scalars, strings and bytes (both Lin String), bool, enums as I32, optional presence, repeated fields including packed numbers, nested messages and maps as lists of entry messages.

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

### Lin-to-Lin Echo

[The Echo test](tests/interop/echo.lin) starts a Lin server on an ephemeral loopback port and calls it with the generated Lin client over TLS and h2c. Each run checks empty and binary messages, gzip and a final uncompressed call on the same client. No Go peer is required.

Generate the bindings in a fresh `src/testpb` directory or reuse the bindings from the grpc-go check below. Use a trusted test certificate valid for 127.0.0.1 and its matching key.

```sh
mkdir -p src/testpb .lin
protoc -Itests/interop --plugin=protoc-gen-lin=tools/protoc-gen-lin --lin_out=src/testpb rpc.proto
lin build tests/interop/echo.lin -o .lin/lin-echo
CERT=/path/to/test-cert.pem KEY=/path/to/test-key.pem .lin/lin-echo
```

### grpc-go v1.86.0 interop

The runner covers Lin to Go, Go to Lin and Lin to Lin under TLS and h2c. It checks client streaming, server streaming and bidirectional streaming, including server-first messages, concurrent reads and writes, half-close and EOF. The Lin to Go run also replaces the server during an active stream with RPC retries disabled.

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

### Official Go client against Lin

The [official test runner](tests/interop/official.py) runs the 18 cases in grpc-go v1.86.0's `interop_test.sh`, including both ORCA cases, against a single Lin TestService process per transport. It fails if the process exits during the run. The descriptor helper flattens the upstream TestService schemas for the Lin generator. The extra Go module dependencies stay in the build directory.

```sh
mkdir -p .lin src/officialpb
(cd tests/interop && go run ./descriptor) > .lin/interop.desc
protoc -Itests/interop --descriptor_set_in=.lin/interop.desc --plugin=protoc-gen-lin=tools/protoc-gen-lin --lin_out=src/officialpb interop.proto orca.proto
lin build tests/interop/official.lin -o .lin/official
cp tests/interop/go.mod .lin/official.mod
cp tests/interop/go.sum .lin/official.sum
(cd tests/interop && go build -mod=mod -modfile=../../.lin/official.mod -o ../../.lin/go-client google.golang.org/grpc/interop/client)
grpc_dir=$(cd tests/interop && go list -m -f '{{.Dir}}' google.golang.org/grpc)
python3 tests/interop/official.py .lin/official .lin/go-client "$grpc_dir" "$CERT" "$KEY"
```
