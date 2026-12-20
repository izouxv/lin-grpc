# lin-grpc

**Experimental** · Lin 0.16.1 · OpenSSL 3 · nghttp2

Use `import grpc` for clients and servers. The package depends on [lin-tls](https://github.com/izouxv/lin-tls) 0.1.2 for TLS and includes HTTP/2 and pure Lin gzip. Compatibility work targets grpc-go v1.86.0. See [test coverage](#verification-and-availability) for remaining gaps.

## Installation

**While 0.1.2 is in development**, the Git examples below use the existing main branch and TLS 0.1.1. To try that version, use the [copy-and-run Echo demo](#echo-server-and-client) or add both lines below under `[dependencies]` in your project's `lin.toml`. Lin 0.16.1 does not resolve transitive dependencies from Git checkouts. Run `lin fetch` and keep `lin.lock` to pin the resolved commits.

```toml
grpc = { git = "https://github.com/izouxv/lin-grpc.git", branch = "main" }
tls = { git = "https://github.com/izouxv/lin-tls.git", tag = "0.1.1" }
```

**After [Lin Packages](https://github.com/linlang-dev/packages) lists both 0.1.2 releases**, use this single command in a fresh project instead. The registry resolves TLS automatically.

```sh
lin add izouxv/lin-grpc --as grpc --version 0.1.2
```

Upgrading from 0.1.0? Remove the old `tls` alias for lin-grpc, change `import tls.grpc` to `import grpc`, change `import tls.http2` to `import grpc.http2` and regenerate bindings with the matching plugin.

## Supported features

- Unary, client-streaming, server-streaming and bidirectional RPCs over TLS with ALPN `h2` or explicit h2c. [Generated bindings](#protoc-gen-lin) include typed clients and server registration.
- Multiplexed streams, half-close, cancellation, deadlines, interceptors, ordered metadata, structured error details and pure Lin gzip.
- [Connection state and keepalive](#connection-state-and-keepalive), runtime address updates, `pick_first`, `round_robin`, opt-in unary retries and graceful server shutdown.
- Optional health checks, reflection and server-side ORCA reports. Go is used for interoperability testing and is not a runtime dependency.

## Echo server and client

Use Lin 0.16.1, Git, `protoc`, Python 3 with `protobuf` and the [runtime libraries](#runtime-dependencies). On macOS with Homebrew, install the prerequisites in your shell with these commands.

```sh
brew install openssl@3 libnghttp2 protobuf
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install protobuf
```

Paste the following block into a POSIX shell in a directory without a `lin-grpc-demo` subdirectory. It generates both bindings, starts an h2c server on loopback port 50051, prints `hello` from the client and stops the server. No certificates are needed for this demo.

```sh
(
set -e
mkdir lin-grpc-demo
cd lin-grpc-demo
cat > lin.toml <<'TOML'
[package]
name = "demo"
version = "0.1.0"
entry = "client.lin"

[dependencies]
grpc = { git = "https://github.com/izouxv/lin-grpc.git", branch = "main" }
tls = { git = "https://github.com/izouxv/lin-tls.git", tag = "0.1.1" }
TOML
lin fetch
cat > echo.proto <<'PROTO'
syntax = "proto3";
package demo;

message Message { string text = 1; }

service Echo {
  rpc Say(Message) returns (Message);
}
PROTO
mkdir pb
protoc -I. --plugin=protoc-gen-lin=.lin/deps/grpc/tools/protoc-gen-lin --lin_out=pb echo.proto
cat > server.lin <<'LIN'
import std.net
import grpc
import pb

struct Service {}

def Service: pb.EchoServer {
    pub fun Say(self, ctx: grpc.Context, req: pb.Message) -> pb.Message ! grpc.Status {
        .Ok(req)
    }
}

pub fun Main() {
    var server = grpc.Server.New("", "")
    server.plain = true
    pb.RegisterEchoServer(server, Service{})
    match net.TcpListener.Listen("127.0.0.1", 50051) {
        .Ok(listener) => {
            Println("Listening on 127.0.0.1:50051")
            if let .Err(e) = server.Serve(listener) { Println(e) }
        }
        .Err(e) => Println(e)
    }
}
LIN
cat > client.lin <<'LIN'
import grpc
import pb

pub fun Main() {
    var conn = grpc.ClientConn.New("127.0.0.1", 50051, "")
    conn.plain = true
    defer { conn.Close() }
    let client = pb.NewEchoClient(conn)
    match client.Say(grpc.Context.New(), pb.Message{ text: "hello" }) {
        .Ok(reply) => Println(reply.text)
        .Err(e) => Println(e.message)
    }
}
LIN
lin build server.lin -o server
lin build client.lin -o client
./server &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
sleep 1
kill -0 "$pid"
./client
)
```

To run the two programs separately, run `cd lin-grpc-demo && ./server` in one terminal and `cd lin-grpc-demo && ./client` in another.

## Current limitations

- **Transport and authentication.** Connections use IPv4 TCP. TLS clients verify the server, including its name or IP address. Mutual TLS and IPv6 are unsupported. Cleartext mode requires explicit HTTP/2 prior knowledge (h2c) on both peers. There is no HTTP/1.1 upgrade path.
- **Generated code compatibility.** Regenerate existing bindings with the current plugin. The standalone `grpc.Unary` helper, generated unary shortcuts and per-method registration functions have been removed. Each service now has a client constructor and a single server registration function.
- **Message size.** `ClientConn` and `Server` buffer each complete message, even in streaming RPCs. By default, both the received payload and the decoded message must fit within 4 MiB. Set `ctx.limit` for responses and `server.limit` for requests, in bytes. Increasing a limit also increases potential memory use. Gzip is the only supported compression codec.
- **Concurrency and backpressure.** Each stream supports one reader and one writer at a time. The server advertises 100 concurrent streams per connection. Incoming headers and trailers share a 64 KiB budget per stream. If another fragment or event arrives when the 512-entry receive queue is full, the stream resets. Read responses promptly or cancel the call.
- **Timeouts and shutdown.** An RPC deadline can expire while the system resolver or TCP connection attempt is still running. `GracefulStop()` has no forced shutdown timeout. An unfinished TLS handshake or a long-lived stream can delay shutdown.
- **Linux ARM64 reconnects.** One TLS loopback run stalled after clearing and restoring the address list. A bounded rerun and a separate 25-cycle address replacement test passed. The cause has not been established. Run the suite with its process timeouts enabled.
- **Discovery and routing.** Hostnames use IPv4 DNS at dial time. There is no background DNS refresh. Call `UpdateAddresses` to replace endpoints. Existing streams drain on removed connections. Only `pick_first` and `round_robin` are available. ORCA reports do not influence client routing. xDS and channelz are unsupported.
- **Call policy.** There is no grpc-go JSON service configuration or `WaitForReady` option. Retries are off by default. Only explicitly idempotent unary calls can retry after `UNAVAILABLE` before initial response headers. Streaming calls are never replayed.
- **Keepalive.** Each peer enables PING independently. Keepalive is off by default. The client does not increase the PING interval after a `too_many_pings` GOAWAY. Server connection age has no random jitter. See [timer settings](#connection-state-and-keepalive) before enabling idle PINGs.
- **Code generation.** [protoc-gen-lin](tools/protoc-gen-lin) accepts self-contained proto3 schemas. It rejects imports, explicit `oneof` groups and extensions. Maps become lists of entry messages and enums become `I32` values. Unknown fields are discarded on decode, so decoding and re-encoding can lose data from newer schemas.

On macOS and Linux the transport sets `MSG_NOSIGNAL` per write. [The send helper](https://github.com/izouxv/lin-tls/blob/0.1.1/tls/send.lin) uses Lin 0.16.1 TCP field offsets and netpoll functions. Recheck these when upgrading Lin. Windows uses the standard TCP sender.

### Verification and availability

The [three-way RPC suite](tests/interop/run.py) exercises all four RPC shapes. The separate [TestService checks](#lin-client-against-grpctestingtestservice) use the 18 scenarios from grpc-go v1.86.0. Version 0.1.2 uses [generated nghttp2 bindings](#regenerating-the-ffi). Tests ran on macOS and Linux ARM64. Linux x86_64 and Windows x64 were cross-compiled. Each reported runtime pass covers both TLS and h2c.

| Platform | RPC suite | TestService scenarios |
| --- | --- | --- |
| macOS Apple Silicon | All three directions passed | 18/18 each for Lin → Go, Go → Lin and Lin → Lin |
| Linux ARM64 container | All three directions passed | Go → Lin 18/18. Intermittent Lin client failures on TLS and h2c. |
| Linux x86_64 | Cross-compiled only for 0.1.2 | No recorded TestService result |
| Windows x64 | Cross-compiled only | Native execution unverified |

A separate macOS run verified TLS 1.3 and ALPN `h2` from Lin to Go and from Go to Lin. The Linux ARM64 reconnect issue above remains open. In separate Linux ARM64 TestService runs, the Lin client intermittently exceeded its deadline with both Go and Lin servers. A 0.1.1 control run also exceeded its deadline. The cause is unknown.

**Upstream test coverage.** The [case inventory](tests/grpc-go/cases.tsv) tracks named tests separately from interoperability scenarios. Only fully ported cases count as equivalent passes. The first row is a subset of the second.

| grpc-go v1.86.0 scope | Ported and passed | Partial | Deliberate differences | Pending | Excluded | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Root, `test` and `internal/transport` directly | 69 | 55 | 19 | 371 | 38 | 552 |
| All indexed packages | 78 | 64 | 19 | 1,142 | 925 | 2,228 |

The 19 differences preserve the 64 KiB header budget and the explicit unary retry policy. For example, `TestInvokeLargeErr` expects a 1 MiB error message, which exceeds the header budget. See [how to run the ports](#grpc-go-v1860-test-ports) for the counting rules and test commands.

There is no project-wide license file. The [license](tests/grpc-go/LICENSE) and [notice](tests/grpc-go/NOTICE.txt) under `tests/grpc-go` accompany the upstream test material.

## Regenerating the FFI

The generator reads `nghttp2/nghttp2.h` for 20 functions and the four [C record layouts](grpc/http2/records.lin). It preserves the names used by the transport. The data-source union and the callback address each occupy one pointer-sized slot. The first member of the frame union is the frame header. The callback implementations stay in Lin.

Only maintainers changing the bindings need [bindgen 0.1.0](https://github.com/lin-community/bindgen/tree/0.1.0), Clang, Python 3.9+ and the development headers. Applications use the checked-in files. Bindgen's static mode emits private `@Extern` declarations here. The native libraries still load dynamically.

The following commands reproduce the check on Apple Silicon with Lin 0.16.1, Apple Clang 21 and nghttp2 1.68.1. Run from the repository root with `LIN_HOME` set to the Lin installation. Header versions can affect the generated parameter names.

```sh
(
set -e
tmp=$(mktemp -d)
git clone --depth 1 --branch 0.1.0 https://github.com/lin-community/bindgen.git "$tmp/bindgen"
test "$(git -C "$tmp/bindgen" rev-parse HEAD)" = "197197e0c614f690eaff3c72eddf700e9966c540"
export BINDGEN="$tmp/bindgen-cli"
(cd "$tmp/bindgen" && lin build cmd/bindgen -o "$BINDGEN")
python3 tools/generate_ffi.py --include "$(brew --prefix libnghttp2)/include" --check
)
```

Remove `--check` to regenerate the macOS, Linux and Windows bindings together. Review the diff and rerun the interop tests before committing.

## Runtime dependencies

| Target | OpenSSL 3 shared libraries |
| --- | --- |
| Apple Silicon macOS | `brew install openssl@3` under `/opt/homebrew` |
| Linux x86_64 or ARM64 (glibc) | `libssl.so.3` and `libcrypto.so.3` |
| Windows x64 | `libssl-3-x64.dll` and `libcrypto-3-x64.dll` from the same distribution beside the executable |

For low-level TLS streams and verification examples, see [lin-tls](https://github.com/izouxv/lin-tls/tree/0.1.1).

## HTTP/2 and gRPC

Import `grpc.http2` or `grpc` when needed. These modules also require nghttp2. Install `libnghttp2` with Homebrew on Apple Silicon, `libnghttp2.so.14` on Linux or `libnghttp2-14.dll` on Windows x64.

- `http2.Request(host, port, caFile, method, path, contentType, body)` returns `std.http.Response ! String`. It opens one verified h2 connection per GET or POST. Headers and trailers share a lowercase last-value map. Responses are buffered with limits of 64 KiB of header list size and 16 MiB of body.

### Streaming and reusable connections

Use the bindings generated in the [Echo demo](#echo-server-and-client). By default, both roles require TLS with ALPN `h2`, and the client verifies the server. Set `plain = true` explicitly on each role for cleartext prior-knowledge h2c.

```lin
import grpc
import pb

pub fun Echo(client: dyn pb.EchoClient, text: String) -> pb.Message ! grpc.Status {
    var ctx = grpc.Context.New()
    ctx.TimeoutMillis(3000)
    ctx.compress = true
    ctx.metadata.Push(.("request-id", "example"))
    client.Say(ctx, pb.Message{ text: text })
}
```

- Create a shared `grpc.ClientConn.New(host, port, caFile)`, configure it before use and call `Close()` when finished. Append endpoints to `targets` and set `policy` to `pick_first` (default) or `round_robin`. One HTTP/2 session is reused per selected endpoint. After GOAWAY, new calls use a replacement session while existing streams drain. Client interceptors run before opening each attempt.
- Create a fresh `grpc.Context.New()` per call. `metadata`, `headers` and `trailers` are lists of key and value pairs. Use lowercase keys and raw bytes for `-bin` values. Read response metadata after receiving the response. Only unary calls retry, and only for UNAVAILABLE before initial headers when `idempotent = true` and `attempts > 1`. The same deadline applies to all attempts.
- Each stream supports one reader and one writer concurrently. `Recv()` returns `.Ok(.None)` for clean completion. An empty message is still a value. Drain the response or call `ctx.Cancel()`.
- Create `grpc.Server.New(certFile, keyFile)`, register each service and configure interceptors before calling `Serve(listener)`. Serve owns the TCP listener. Set headers before the first send. Server interceptors receive the stream and next handler. Call `GracefulStop()` outside a handler to stop accepting and drain active streams.
- Call `EnableHealth()` after registration to serve Check, List and Watch. `SetServing(name, bool)` updates a service. `EnableReflection()` enables v1 and v1alpha service listing and lookup by filename or generated symbol. File descriptors are supplied by generated registration functions.
- Both peers accept gzip. Set `ctx.compress = true` to compress requests. The server uses gzip for replies when the client sends `grpc-encoding: gzip` and advertises gzip support. Each message has an independent compression history. The two codec files under `grpc/gzip` are identical to the original pure Lin package `lin-gzip` at commit `9f62a4b`. No zlib or Go runtime is needed.
- For optional ORCA v3 server reporting, set the per-RPC trailer with `grpc.SetMetadata(ctx.trailers, "endpoint-load-metrics-bin", [report])` in a unary handler. Register `server.EnableORCA(() => current.Get())` before serving to publish out-of-band reports. Both take serialized `OrcaLoadReport` bytes. The provider must be concurrency-safe and return promptly. Subscribers receive a report immediately, then at their requested interval with a one-second minimum. Both features are opt-in and leave client balancing unchanged.

See [the three-way example](tests/interop/peer.lin) for generated unary, client streaming, server streaming and bidirectional RPCs.

### Connection state and keepalive

`conn.GetState()` returns `IDLE`, `CONNECTING`, `READY`, `TRANSIENT_FAILURE` or `SHUTDOWN`. `conn.Connect()` starts an asynchronous connection attempt. Readiness requires the peer's HTTP/2 SETTINGS. `conn.WaitForStateChange(ctx, previous)` returns false on cancellation or timeout. Read the state again after each wakeup. Call `Connect` again or start another RPC after failure. An opened RPC is never automatically replayed on a replacement connection.

Use `conn.UpdateAddresses([.("127.0.0.1", 50051)])` to replace the endpoint list at runtime. New calls use the new list. Removed sessions drain their existing streams. An empty list reports failure. Only mutate `targets` directly before first use. Hostnames use the existing IPv4 resolver. The application supplies address updates. No DNS watcher runs in the background.

Keepalive is off by default. Set fields on `conn.keepalive` or `server.keepalive` before use. Durations are milliseconds.

| Field | Behavior |
| --- | --- |
| `intervalMillis` | A positive interval enables PING. The client minimum is 10000 and the server minimum is 1000. |
| `timeoutMillis` | Close an unresponsive transport after this interval following a PING. The default is 20000. |
| `permitWithoutStream` | Permit client PINGs with no active calls. Set it on both peers when needed. |
| `minTimeMillis` | Server enforcement interval for client PINGs. Defaults to 300000 when enforcement is enabled. |
| `maxIdleMillis` | Drain a server connection with no streams after this interval. |
| `maxAgeMillis`, `graceMillis` | Send GOAWAY at the configured age. A positive grace period limits remaining stream lifetime. Zero grace allows existing streams to finish. |

Server enforcement activates with keepalive, idle or age limits, a positive minimum interval or permission for idle PINGs. More than two strikes causes GOAWAY with `too_many_pings`. Timers use the connection's monotonic clock. Connection age is deterministic. The client does not adjust its configured interval after GOAWAY.

### Metadata and status details

Use `grpc.CopyMetadata(md)`, `grpc.JoinMetadata([a, b])`, `grpc.GetMetadata(md, key)`, `grpc.SetMetadata(md, key, values)`, `grpc.AppendMetadata(md, key, values)` and `grpc.DeleteMetadata(md, key)`. Helpers normalize key case and preserve the order of values for each key. A server interceptor can flush accumulated headers with `stream.SendHeader(extra)` before sending a message. A second call returns an error.

For an error, call `ctx.SetDetails(status, [.(typeURL, serializedValue)])` and return `.Err(status)` from a unary handler or `status` from a streaming handler. Streaming handlers obtain `ctx` from `stream.Context()`. The client reads `ctx.details` as ordered protobuf Any type URLs and byte values after the RPC. The raw `google.rpc.Status` remains in `ctx.trailers` under `grpc-status-details-bin`. A conflicting code yields INTERNAL. Applications decode the individual Any values. Invalid UTF-8 in the error message drops structured details.

### protoc-gen-lin

The commands below run from the lin-grpc repository root. In an application, use the plugin path from the Echo demo. The plugin consumes a standard CodeGeneratorRequest. It needs Python 3 and the Python `protobuf` package on the build host. With `protoc-gen-lin` on PATH, omit the explicit `--plugin` flag. Use a fresh output directory for each Lin module, passing its schemas together in one invocation.

```sh
mkdir -p testpb
protoc -Itests/proto --plugin=protoc-gen-lin=tools/protoc-gen-lin --lin_out=testpb echo.proto
lin build tests/grpc_peer.lin -o grpcpeer
```

This generates `Ping`, `Pong`, their codecs, the `EchoClient` and `EchoServer` traits, `NewEchoClient` and `RegisterEchoServer`. See the [typed client](tests/grpc_peer.lin). Use standalone proto3 schemas with distinct, Lin-compatible names. Supported fields include numeric scalars, strings and bytes (both Lin String), bool, enums as I32, optional presence, repeated fields including packed numbers, nested messages and maps as lists of entry messages.

The [Transfer schema](tests/interop/rpc.proto) and [Lin client and server](tests/interop/peer.lin) demonstrate all four RPC shapes. Construct the client with `testpb.NewTransferClient(conn)` and register the implementation once with `testpb.RegisterTransferServer(server, service)`.

| RPC | Client | Server implementation |
| --- | --- | --- |
| Unary | `client.Echo(ctx, req)` | `Echo(self, ctx, req)` returns `.Ok(reply)` or `.Err(status)` |
| Server streaming | `client.Expand(ctx, req)`, then `Recv()` until EOF | `Expand(self, req, stream)` calls `Send(reply)` |
| Client streaming | `client.Collect(ctx)`, then `Send(req)` and `CloseAndRecv()` | `Collect(self, stream)` reads with `Recv()` and finishes with `SendAndClose(reply)` |
| Bidirectional | `client.Chat(ctx)` supports `Send(req)`, `CloseSend()` and `Recv()` | `Chat(self, stream)` can `Send(reply)` and `Recv()` independently |

Streaming handlers return `grpc.OK()` or a failure status. Unimplemented methods default to `UNIMPLEMENTED` (12). Generated bindings handle method paths and serialization using the low-level `ClientConn.Invoke`, `ClientConn.Open` and `Server.Register` APIs.

### Interoperability checks

With a test certificate valid for 127.0.0.1 and its key, Node.js, and Python packages `grpcio` and `grpcio-tools`, run the following after generation.

```sh
lin test . --no-cache
lin build tests/http2_peer.lin -o h2peer
node tests/http2.mjs ./h2peer /path/to/test-cert.pem /path/to/test-key.pem
mkdir -p .lin/py
python3 -m grpc_tools.protoc -Itests/proto --python_out=.lin/py --grpc_python_out=.lin/py echo.proto
PYTHONPATH=.lin/py python3 tests/grpc_test.py ./grpcpeer /path/to/test-cert.pem /path/to/test-key.pem
```

### grpc-go v1.86.0 test ports

[The inventory](tests/grpc-go/cases.tsv) lists 2,228 named tests from the [v1.86.0 source](https://github.com/grpc/grpc-go/tree/v1.86.0), including subpackages. It counts each named Test function or suite method once, without expanding table rows, subtests or suite entry points named just `Test`. The source column and line number identify the original. This is an incomplete port. Only `ported` counts as an equivalent pass. `partial` identifies a subset of assertions. `difference` records deliberate limits on headers and retries. `pending` and `excluded` are unported. Go-specific runtime tests, xDS and channelz have exclusion notes.

The [runner](tests/grpc-go/run.py) executes Lin tests and checks the mapped assertions in both TLS and h2c logs for each loopback program. It fails on a missing assertion, timeout, build error or test failure. A successful exit covers the mapped assertions only. Python orchestrates the programs. No Go runtime, generated bindings or external server is required. Use a trusted test certificate valid for 127.0.0.1 and its matching key.

```sh
export CERT=/path/to/test-cert.pem KEY=/path/to/test-key.pem
python3 tests/grpc-go/run.py
# Optional source inventory verification with a local v1.86.0 checkout
python3 tests/grpc-go/run.py --source /path/to/grpc-go
```

### Lin-to-Lin Echo

[The Echo test](tests/interop/echo.lin) starts a Lin server on an ephemeral loopback port and calls it with the generated Lin client over TLS and h2c. Each run checks empty and binary messages, gzip and a final uncompressed call on the same client. No Go peer is required.

Generate the bindings in a fresh `testpb` directory or reuse the bindings from the grpc-go check below. Use a trusted test certificate valid for 127.0.0.1 and its matching key.

```sh
mkdir -p testpb .lin
protoc -Itests/interop --plugin=protoc-gen-lin=tools/protoc-gen-lin --lin_out=testpb rpc.proto
lin build tests/interop/echo.lin -o .lin/lin-echo
CERT=/path/to/test-cert.pem KEY=/path/to/test-key.pem .lin/lin-echo
```

### grpc-go v1.86.0 interop

The runner covers Lin to Go, Go to Lin and Lin to Lin under TLS and h2c. It checks client streaming, server streaming and bidirectional streaming, including server-first messages, concurrent reads and writes, half-close and EOF. The Lin to Go run also replaces the server during an active stream with RPC retries disabled.

Use Go 1.26 or later, protoc, protoc-gen-go and protoc-gen-go-grpc for the test peer. Generate all the Lin test schemas in a single invocation in a fresh `testpb` directory. Set `CERT` and `KEY` to paths of a test certificate valid for 127.0.0.1 and its matching key.

```sh
mkdir -p testpb .lin/py
protoc -Itests/interop -Itests/proto --plugin=protoc-gen-lin=tools/protoc-gen-lin --lin_out=testpb rpc.proto fields.proto echo.proto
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
mkdir -p .lin officialpb
(cd tests/interop && go run ./descriptor) > .lin/interop.desc
protoc -Itests/interop --descriptor_set_in=.lin/interop.desc --plugin=protoc-gen-lin=tools/protoc-gen-lin --lin_out=officialpb interop.proto orca.proto
lin build tests/interop/official.lin -o .lin/official
cp tests/interop/go.mod .lin/official.mod
cp tests/interop/go.sum .lin/official.sum
(cd tests/interop && go build -mod=mod -modfile=../../.lin/official.mod -o ../../.lin/go-client google.golang.org/grpc/interop/client)
grpc_dir=$(cd tests/interop && go list -m -f '{{.Dir}}' google.golang.org/grpc)
python3 tests/interop/official.py .lin/official .lin/go-client "$grpc_dir" "$CERT" "$KEY"
```

### Lin client against grpc.testing.TestService

[The Lin client](tests/grpc-go/testservice.lin) implements all 18 case names from grpc-go v1.86.0's interop script. It uses generated bindings and checks the payloads, status, metadata and stream endings itself. The ORCA cases inspect the trailer and the reporting stream directly. They do not change routing or test a load balancer. The two short soak checks each issue ten RPCs. These interoperability checks are separate from the named Go test inventory.

Generate `officialpb` as above. Start the Lin or Go TestService on loopback with ORCA enabled. For the Lin peer, run `CERT="$CERT" KEY="$KEY" .lin/official` in another terminal and use its printed port. Set `PORT` to that port before running the client.

```sh
lin build tests/grpc-go/testservice.lin --opt speed -o .lin/testservice
CA="$CERT" PORT="$PORT" .lin/testservice
```

For an explicit h2c run, start the Lin peer with `CERT="" KEY="" .lin/official`, update `PORT` and run `CA="" PORT="$PORT" .lin/testservice`.
