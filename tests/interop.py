"""Run with a test-only certificate valid for 127.0.0.1 but not localhost."""
import http.client
import os
import socket
import ssl
import subprocess
import sys

peer, cert, key = sys.argv[1:]
payload = bytes(range(256)) * 128


def read_exact(conn, size):
    result = bytearray()
    while len(result) < size:
        chunk = conn.recv(size - len(result))
        assert chunk, "short read"
        result.extend(chunk)
    return result


def check(client, version, *, host="127.0.0.1", ca=cert, alpn="h2", failure=""):
    label = ("client" if client else "server", version.name, host, bool(ca), alpn, failure)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if client else ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = context.maximum_version = version
    names = []
    context.set_alpn_protocols([alpn] if alpn else [])
    if client:
        context.load_cert_chain(cert, key)
        context.set_servername_callback(lambda sock, name, ctx: names.append(name))
    else:
        context.load_verify_locations(cert)
    with socket.socket() as listener:
        listener.settimeout(8)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        env = dict(os.environ, HOSTNAME_TEST=host if client else "", CA=ca, CERT=cert, KEY=key,
                   PORT=str(listener.getsockname()[1] if client else 0))
        p = subprocess.Popen([peer], env=env, stdout=subprocess.PIPE, text=True)
        try:
            if client:
                sock, _ = listener.accept()
            else:
                port = int(p.stdout.readline())
                sock = socket.create_connection(("127.0.0.1", port), 8)
            sock.settimeout(8)
            with context.wrap_socket(sock, server_side=client, server_hostname=None if client else host,
                                     suppress_ragged_eofs=False) as conn:
                assert conn.version() == ("TLSv1.3" if version == v13 else "TLSv1.2")
                assert (conn.selected_alpn_protocol() or "") == alpn
                if alpn == "http/1.1":
                    if client:
                        with conn.makefile("rb") as headers:
                            assert headers.readline() == b"GET /health HTTP/1.1\r\n"
                            assert http.client.parse_headers(headers)["Host"] == "127.0.0.1:" + env["PORT"]
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
                    else:
                        conn.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
                        response = http.client.HTTPResponse(conn)
                        response.begin()
                        assert response.status == 200 and response.read() == b"ok"
                    conn.unwrap().close()
                elif client:
                    assert read_exact(conn, 4) == b"ping"
                if alpn != "http/1.1" and failure != "unexpected EOF":
                    conn.sendall(payload)
                    assert read_exact(conn, len(payload)) == payload
                    conn.unwrap().close()
        except (ssl.SSLError, ConnectionError):
            if not failure:
                raise
        finally:
            try:
                out = p.communicate(timeout=8)[0]
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                raise
    if client:
        assert names == (["localhost"] if host == "localhost" else [None]), (label, names, out)
    if failure:
        assert p.returncode == 1 and failure in out, (label, p.returncode, out)
    else:
        assert p.returncode == 0 and out.strip() == "ALPN=" + alpn, (label, p.returncode, out)
    print("PASS", *label, flush=True)


v12, v13 = ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3
for version in (v13, v12):
    for client in (True, False):
        check(client, version)
check(True, v13, host="localhost", failure="certificate verify failed")
check(True, v13, ca="", failure="certificate verify failed")
check(False, v13, alpn="other", failure="protocol error")
check(True, v13, alpn="", failure="unexpected EOF")
check(False, v12, alpn="")
check(True, v13, alpn="http/1.1")
check(False, v13, alpn="http/1.1")
