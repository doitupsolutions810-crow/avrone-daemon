import { lookup } from 'node:dns/promises';
import { isIP } from 'node:net';

function ipv4ToNumber(address) {
  const parts = address.split('.').map(Number);
  if (parts.length !== 4 || parts.some(part => !Number.isInteger(part) || part < 0 || part > 255)) {
    return null;
  }
  return parts.reduce((value, part) => (value << 8) | part, 0) >>> 0;
}

function inIpv4Range(address, base, prefix) {
  const value = ipv4ToNumber(address);
  const network = ipv4ToNumber(base);
  if (value === null || network === null) return false;
  const mask = prefix === 0 ? 0 : (0xffffffff << (32 - prefix)) >>> 0;
  return (value & mask) === (network & mask);
}

const DNS_LABEL = /^(?!-)[a-z0-9-]{1,63}(?<!-)$/;

function normalizeDnsHost(value) {
  if (typeof value !== 'string') return null;
  const host = value.trim().toLowerCase().replace(/\.$/, '');
  if (!host || host.length > 253 || isIP(host) || !host.includes('.')) return null;
  const labels = host.split('.');
  if (labels.some(label => !DNS_LABEL.test(label))) return null;
  return host;
}

/**
 * Parse comma-separated exact DNS names. Wildcards, IP literals, URLs and ports
 * are deliberately rejected: each allowed CONNECT destination is operator-selected.
 */
export function parseExactHostAllowlist(raw) {
  if (typeof raw !== 'string') throw new Error('invalid_egress_allowlist');
  const value = raw.trim();
  if (!value) return new Set();
  const hosts = new Set();
  for (const entry of value.split(',')) {
    const host = normalizeDnsHost(entry);
    if (!host) throw new Error('invalid_egress_allowlist');
    hosts.add(host);
  }
  return hosts;
}

export function isExactHostAllowed(host, allowedHosts) {
  const normalized = normalizeDnsHost(host);
  return Boolean(normalized && allowedHosts instanceof Set && allowedHosts.has(normalized));
}

export function isPublicIp(address) {
  const version = isIP(address);
  if (version === 4) {
    const nonPublicRanges = [
      ['0.0.0.0', 8],
      ['10.0.0.0', 8],
      ['100.64.0.0', 10],
      ['127.0.0.0', 8],
      ['169.254.0.0', 16],
      ['172.16.0.0', 12],
      ['192.0.0.0', 24],
      ['192.0.2.0', 24],
      ['192.88.99.0', 24],
      ['192.168.0.0', 16],
      ['198.18.0.0', 15],
      ['198.51.100.0', 24],
      ['203.0.113.0', 24],
      ['224.0.0.0', 4],
      ['240.0.0.0', 4]
    ];
    return !nonPublicRanges.some(([base, prefix]) => inIpv4Range(address, base, prefix));
  }
  if (version !== 6 || address.includes('%')) return false;

  const groups = expandIpv6(address);
  if (!groups) return false;
  const value = groups.reduce((result, part) => (result << 16n) | BigInt(part), 0n);
  const prefixMatches = (base, prefix) => {
    const network = expandIpv6(base);
    if (!network) return false;
    const baseValue = network.reduce((result, part) => (result << 16n) | BigInt(part), 0n);
    return value >> BigInt(128 - prefix) === baseValue >> BigInt(128 - prefix);
  };

  return (
    prefixMatches('2000::', 3) &&
    !prefixMatches('2001::', 23) &&
    !prefixMatches('2001:db8::', 32) &&
    !prefixMatches('2002::', 16) &&
    !prefixMatches('3fff::', 20)
  );
}

export function isBrowserRequestAllowed(raw) {
  let url;
  try {
    url = new URL(raw);
  } catch {
    return false;
  }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return false;
  if (url.port && url.port !== (url.protocol === 'https:' ? '443' : '80')) return false;
  const host = url.hostname.replace(/^\[|\]$/g, '').toLowerCase();
  if (!host || host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local')) {
    return false;
  }
  if (!host.includes('.') && !isIP(host)) return false;
  return !isIP(host) || isPublicIp(host);
}

function expandIpv6(address) {
  const input = address.toLowerCase();
  if (input.includes('.')) {
    const lastColon = input.lastIndexOf(':');
    const ipv4 = ipv4ToNumber(input.slice(lastColon + 1));
    if (ipv4 === null) return null;
    const high = ((ipv4 >>> 16) & 0xffff).toString(16);
    const low = (ipv4 & 0xffff).toString(16);
    address = `${input.slice(0, lastColon + 1)}${high}:${low}`;
  }
  const halves = address.toLowerCase().split('::');
  if (halves.length > 2) return null;
  const left = halves[0] ? halves[0].split(':') : [];
  const right = halves.length === 2 && halves[1] ? halves[1].split(':') : [];
  const missing = 8 - left.length - right.length;
  if ((halves.length === 1 && missing !== 0) || (halves.length === 2 && missing < 1)) return null;
  const parts = [...left, ...Array(missing).fill('0'), ...right];
  if (parts.length !== 8 || parts.some(part => !/^[0-9a-f]{1,4}$/.test(part))) return null;
  return parts.map(part => Number.parseInt(part, 16));
}

export async function resolvePublicHttpUrl(raw, opts = {}) {
  let url;
  try {
    url = new URL(raw);
  } catch {
    throw new Error('invalid_url');
  }
  if (!['http:', 'https:'].includes(url.protocol)) throw new Error('protocol_not_allowed');
  if (url.username || url.password) throw new Error('url_credentials_not_allowed');
  if (url.hash) url.hash = '';
  const host = url.hostname.replace(/^\[|\]$/g, '').toLowerCase();
  if (!host || host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local')) {
    throw new Error('private_or_local_host');
  }

  const expectedPort = url.protocol === 'https:' ? '443' : '80';
  if (url.port && url.port !== expectedPort) throw new Error('port_not_allowed');

  let addresses;
  if (isIP(host)) {
    addresses = [{ address: host }];
  } else {
    addresses = await Promise.race([
      lookup(host, { all: true, verbatim: true }),
      new Promise((_, reject) => {
        const timer = setTimeout(() => reject(new Error('dns_lookup_timeout')), opts.dnsTimeoutMs ?? 3000);
        timer.unref();
      })
    ]);
  }
  if (!addresses.length || addresses.some(entry => !isPublicIp(entry.address))) {
    throw new Error('private_or_local_host');
  }
  return { url, host, addresses };
}
