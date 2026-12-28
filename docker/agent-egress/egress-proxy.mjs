import { createServer, request as httpRequest } from 'node:http';
import { connect as tcpConnect } from 'node:net';
import { randomInt } from 'node:crypto';
import { isExactHostAllowed, parseExactHostAllowlist, resolvePublicHttpUrl } from '/app/public-url.mjs';

const PORT = Number(process.env.AVRONE_EGRESS_PORT || 3128);
const MAX_CONNECTIONS = 128;
const REQUEST_TIMEOUT_MS = 25_000;
const ALLOWED_HOSTS = parseExactHostAllowlist(process.env.AVRONE_EGRESS_ALLOWED_HOSTS || '');
let connections = 0;

if (ALLOWED_HOSTS.size === 0) {
  console.warn('[egress-proxy] no exact destination hosts are allowlisted; all egress is denied');
}

function respondError(response, status, message) {
  response.writeHead(status, {
    'cache-control': 'no-store',
    connection: 'close',
    'content-type': 'text/plain; charset=utf-8'
  });
  response.end(message);
}

function copyResponseHeaders(headers) {
  const copied = { ...headers };
  for (const name of [
    'connection',
    'keep-alive',
    'proxy-authenticate',
    'proxy-authorization',
    'proxy-connection',
    'te',
    'trailer',
    'transfer-encoding',
    'upgrade'
  ]) {
    delete copied[name];
  }
  return copied;
}

function copyRequestHeaders(headers, host) {
  const copied = { ...headers, host, connection: 'close' };
  for (const name of ['proxy-authorization', 'proxy-connection', 'connection', 'host']) {
    delete copied[name];
  }
  copied.host = host;
  copied.connection = 'close';
  return copied;
}

function reserveConnection(socket) {
  if (connections >= MAX_CONNECTIONS) return false;
  connections += 1;
  socket.once('close', () => {
    connections -= 1;
  });
  return true;
}

function publicAddress(addresses) {
  // Prefer IPv4 when available. Some Docker Desktop hosts have no routed IPv6 egress even
  // though DNS returns globally scoped AAAA records; random family selection made CONNECT
  // tunnels fail intermittently. The full DNS set is still validated before selecting an IP.
  const ipv4 = addresses.filter(entry => entry.family === 4);
  const choices = ipv4.length ? ipv4 : addresses;
  return choices[randomInt(choices.length)].address;
}

const proxy = createServer(async (client, response) => {
  if (client.method === 'GET' && client.url === '/_health') {
    response.writeHead(200, { 'cache-control': 'no-store' }).end('ok');
    return;
  }
  if (!reserveConnection(client)) {
    respondError(response, 503, 'proxy_busy');
    return;
  }

  if (!['GET', 'HEAD'].includes(client.method || '')) {
    respondError(response, 405, 'method_not_allowed');
    return;
  }
  if (
    (client.headers['content-length'] !== undefined &&
      String(client.headers['content-length']) !== '0') ||
    client.headers['transfer-encoding'] !== undefined
  ) {
    respondError(response, 400, 'request_body_not_allowed');
    return;
  }

  let upstream;
  try {
    const requested = new URL(client.url || '');
    if (!isExactHostAllowed(requested.hostname, ALLOWED_HOSTS)) {
      throw new Error('destination_host_not_allowlisted');
    }
    const { url, host, addresses } = await resolvePublicHttpUrl(client.url || '');
    if (url.protocol !== 'http:') throw new Error('protocol_not_allowed');
    const address = publicAddress(addresses);
    const family = address.includes(':') ? 6 : 4;
    const port = url.port ? Number(url.port) : url.protocol === 'https:' ? 443 : 80;
    upstream = httpRequest(
      {
        hostname: address,
        family,
        lookup: (_hostname, _options, callback) => callback(null, address, family),
        port,
        method: client.method,
        path: `${url.pathname}${url.search}`,
        headers: copyRequestHeaders(client.headers, url.host),
        timeout: REQUEST_TIMEOUT_MS,
        agent: false
      },
      upstreamResponse => {
        response.writeHead(
          upstreamResponse.statusCode || 502,
          copyResponseHeaders(upstreamResponse.headers)
        );
        upstreamResponse.pipe(response);
      }
    );
    upstream.on('timeout', () => upstream.destroy(new Error('upstream_timeout')));
    upstream.on('error', () => {
      if (!response.headersSent) respondError(response, 502, 'upstream_failed');
      else response.end();
    });
    client.pipe(upstream);
  } catch (error) {
    respondError(response, 403, error instanceof Error ? error.message : 'request_denied');
  }
});

proxy.on('connect', async (request, browserSocket, head) => {
  if (!reserveConnection(browserSocket)) {
    browserSocket.end('HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n');
    return;
  }
  try {
    const target = new URL(`https://${request.url}`);
    if (target.username || target.password) throw new Error('url_credentials_not_allowed');
    if (target.port && target.port !== '443') throw new Error('port_not_allowed');
    if (!isExactHostAllowed(target.hostname, ALLOWED_HOSTS)) {
      throw new Error('destination_host_not_allowlisted');
    }
    // CONNECT is an opaque TCP tunnel. Exact host allowlisting plus public-IP
    // validation limits its destinations; this is not deep TLS/application inspection.
    const { host, addresses } = await resolvePublicHttpUrl(target.href);
    const address = publicAddress(addresses);
    const upstream = tcpConnect({
      host: address,
      port: 443,
      family: address.includes(':') ? 6 : 4
    });
    upstream.setTimeout(REQUEST_TIMEOUT_MS, () => upstream.destroy(new Error('upstream_timeout')));
    browserSocket.once('close', () => upstream.destroy());
    upstream.once('connect', () => {
      browserSocket.write('HTTP/1.1 200 Connection Established\r\n\r\n');
      if (head.length) upstream.write(head);
      upstream.pipe(browserSocket);
      browserSocket.pipe(upstream);
    });
    upstream.on('error', () => browserSocket.destroy());
    browserSocket.on('error', () => upstream.destroy());
  } catch (error) {
    console.warn(
      '[egress-proxy] HTTPS destination denied:',
      error instanceof Error ? error.message : 'unknown'
    );
    browserSocket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
  }
});

proxy.on('clientError', (_error, socket) => {
  socket.end('HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n');
});

proxy.requestTimeout = REQUEST_TIMEOUT_MS;
proxy.headersTimeout = 10_000;
proxy.keepAliveTimeout = 5_000;
proxy.listen(PORT, '0.0.0.0');

function close() {
  proxy.close();
}

process.on('SIGTERM', close);
process.on('SIGINT', close);
