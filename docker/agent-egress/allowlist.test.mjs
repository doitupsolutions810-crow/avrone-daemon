import assert from 'node:assert/strict';
import test from 'node:test';

import { isExactHostAllowed, parseExactHostAllowlist } from './public-url.mjs';

test('empty allowlist denies every destination', () => {
  const allowed = parseExactHostAllowlist('');
  assert.equal(allowed.size, 0);
  assert.equal(isExactHostAllowed('github.com', allowed), false);
});

test('allowlist matches exact DNS names case-insensitively', () => {
  const allowed = parseExactHostAllowlist('github.com,api.github.com');
  assert.equal(isExactHostAllowed('GITHUB.COM', allowed), true);
  assert.equal(isExactHostAllowed('github.com.', allowed), true);
  assert.equal(isExactHostAllowed('api.github.com', allowed), true);
  assert.equal(isExactHostAllowed('raw.githubusercontent.com', allowed), false);
  assert.equal(isExactHostAllowed('evilgithub.com', allowed), false);
});

test('wildcards, IP literals, URLs, ports and malformed entries are rejected', () => {
  for (const value of [
    '*.github.com',
    '192.0.2.10',
    'https://github.com',
    'github.com:443',
    'github.com/path',
    'github..com',
    'github.com,,api.github.com'
  ]) {
    assert.throws(() => parseExactHostAllowlist(value), /invalid_egress_allowlist/);
  }
});

test('subdomains do not inherit permission from a parent domain', () => {
  const allowed = parseExactHostAllowlist('github.com');
  assert.equal(isExactHostAllowed('github.com', allowed), true);
  assert.equal(isExactHostAllowed('api.github.com', allowed), false);
  assert.equal(isExactHostAllowed('notgithub.com', allowed), false);
});
