// Unit checks for the expected-negative HTTP accounting (pure Node, no browser).
import assert from 'node:assert/strict';
import { consumeExpected, pathOf } from './http_expectations.mjs';

let checks = 0;
const check = (name, fn) => {
  fn();
  checks += 1;
  console.log('PASS  ' + name);
};

const base = 'http://127.0.0.1:8017';

check('absolute and relative URLs resolve to the same path', () => {
  assert.equal(pathOf(base + '/api/runs/abc/cancel'), '/api/runs/abc/cancel');
  assert.equal(pathOf('/api/runs/abc/cancel'), '/api/runs/abc/cancel');
});

check('a registered 409 is consumed and not reported', () => {
  const result = consumeExpected(
    [{ url: base + '/api/runs/abc/cancel', status: 409 }],
    [{ url: '/api/runs/abc/cancel', status: 409 }]);
  assert.equal(result.unexpected.length, 0);
  assert.equal(result.matched, 1);
});

check('an unregistered 409 stays unexpected', () => {
  const result = consumeExpected(
    [{ url: base + '/api/runs/abc/cancel', status: 409 }],
    [{ url: '/api/runs/other/cancel', status: 409 }]);
  assert.equal(result.unexpected.length, 1);
});

check('one registration absorbs only one of two identical responses', () => {
  const result = consumeExpected(
    [{ url: base + '/api/runs/abc/cancel', status: 409 },
     { url: base + '/api/runs/abc/cancel', status: 409 }],
    [{ url: '/api/runs/abc/cancel', status: 409 }]);
  assert.equal(result.unexpected.length, 1);
  assert.equal(result.unexpected[0].status, 409);
});

check('a registered 404 does not absorb a 500 on the same path', () => {
  const result = consumeExpected(
    [{ url: base + '/api/runs/abc/cancel', status: 500 }],
    [{ url: '/api/runs/abc/cancel', status: 404 }]);
  assert.equal(result.unexpected.length, 1);
  assert.equal(result.unexpected[0].status, 500);
});

check('unrelated 404s remain unexpected', () => {
  const result = consumeExpected(
    [{ url: base + '/api/review/missing', status: 404 }],
    [{ url: '/api/runs/abc/cancel', status: 404 }]);
  assert.equal(result.unexpected.length, 1);
});

console.log('\nHTTP EXPECTATIONS: ' + checks + '/' + checks + ' PASS');
process.exit(0);
