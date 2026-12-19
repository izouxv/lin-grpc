import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createSecureServer } from 'node:http2';
import { spawn } from 'node:child_process';

const [peer, cert, key] = process.argv.slice(2);
const server = createSecureServer({
  cert: readFileSync(cert), key: readFileSync(key), minVersion: 'TLSv1.3',
});
server.on('stream', (stream, headers) => {
  assert.equal(stream.session.alpnProtocol, 'h2');
  assert.equal(headers[':method'], 'GET');
  assert.equal(headers[':path'], '/health');
  stream.respond({ ':status': 200 });
  stream.end('healthy');
});
server.listen(0, '127.0.0.1', () => {
  const env = { ...process.env, PORT: String(server.address().port), CA: cert };
  const child = spawn(peer, [], { env, timeout: 12000 });
  let output = '';
  child.stdout.on('data', part => output += part);
  child.stderr.pipe(process.stderr);
  child.on('close', (code, signal) => {
    server.close();
    assert.equal(code, 0, signal || output);
    assert.equal(output.trim().replaceAll('\r', ''), '200\nhealthy');
    console.log('PASS HTTP/2 GET over TLS 1.3');
  });
});
