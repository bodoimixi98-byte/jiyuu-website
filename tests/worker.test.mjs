import test from 'node:test';
import assert from 'node:assert/strict';
import worker from '../cloudflare/worker.mjs';

const request = (path, init) => new Request('https://jiyuu.io.vn' + path, init);

test('redirects www to HTTPS without losing the payOS return query', async () => {
  const res = await worker.fetch(new Request('http://www.jiyuu.io.vn/?don=xong&orderCode=123'));
  assert.equal(res.status, 308);
  assert.equal(res.headers.get('location'), 'https://jiyuu.io.vn/?don=xong&orderCode=123');
});

test('serves the storefront independently of the API', async () => {
  const res = await worker.fetch(request('/'), {ASSETS:{fetch: () => new Response('Jiyu')}});
  assert.equal(res.headers.get('x-frame-options'), 'DENY');
  assert.equal(res.headers.get('referrer-policy'), 'no-referrer');
  assert.equal(await res.text(), 'Jiyu');
});

test('rejects cross-origin forms, never accepts statements and forwards MoMo IPN to the verifier', async t => {
  const proxy = t.mock.method(globalThis, 'fetch', async () => new Response(null, {status:204}));
  const bad = {method:'POST', headers:{origin:'https://example.org'}, body:'{}'};
  for (const path of ['/api/auth/login','/api/auth/logout','/api/checkout']) {
    assert.equal((await worker.fetch(request(path, bad))).status, 403);
  }
  assert.equal((await worker.fetch(request('/api/credits', bad))).status, 404);
  assert.equal(proxy.mock.calls.length, 0);
  assert.equal((await worker.fetch(request('/api/momo-ipn', bad))).status, 204);
  assert.equal(proxy.mock.calls[0].arguments[0].href, 'https://api.jiyuu.io.vn/api/momo-ipn');
});

test('rejects unknown routes, oversized uploads and wrong methods', async () => {
  assert.equal((await worker.fetch(request('/api/storage/file.zip'))).status, 404);
  assert.equal((await worker.fetch(request('/api/checkout'))).status, 405);
  const big = request('/api/download', {method:'POST', body:'x'.repeat(1024 * 1024 + 1)});
  assert.equal((await worker.fetch(big)).status, 413);
});

test('only sends the intended API data to the tunnel and never caches tickets', async t => {
  const proof = 'jiyu_order_123=' + 'a'.repeat(64);
  const proxy = t.mock.method(globalThis, 'fetch', async () => Response.json({ok:true}));
  const res = await worker.fetch(request('/api/order-status?orderCode=123&extra=ignore', {
    headers:{cookie:'unrelated=abc; ' + proof, authorization:'ignored'},
  }));
  assert.equal(res.status, 200);
  assert.match(res.headers.get('cache-control'), /no-store/);
  const [url, init] = proxy.mock.calls[0].arguments;
  assert.equal(url.href, 'https://api.jiyuu.io.vn/api/order-status?orderCode=123');
  assert.equal(init.headers.get('cookie'), proof);
  assert.equal(init.headers.get('authorization'), null);
});

test('preserves download cookies and passes form bytes through unchanged', async t => {
  const body = 'ticket=123.abcdef';
  const cookie = 'jiyu_dl_123=test; HttpOnly; Secure';
  const proxy = t.mock.method(globalThis, 'fetch', async () =>
    new Response('zip', {headers:{'Set-Cookie':cookie}}));
  const res = await worker.fetch(request('/api/download', {method:'POST', body}));
  assert.equal(await res.text(), 'zip');
  assert.equal(res.headers.get('set-cookie'), cookie);
  assert.equal(new TextDecoder().decode(proxy.mock.calls[0].arguments[1].body), body);
});

test('returns a JSON 503 when the tunnel is offline', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response('Cloudflare', {status:530}));
  const res = await worker.fetch(request('/api/health'));
  assert.equal(res.status, 503);
  assert.ok((await res.json()).error);
});

test('forwards jiyu_session cookie cleanly to auth routes', async t => {
  const proxy = t.mock.method(globalThis, 'fetch', async () => Response.json({ok: true}));
  const sessionCookie = `jiyu_session=12.1999999999.${'b'.repeat(64)}`;
  const orderCookie = `jiyu_order_123=${'a'.repeat(64)}`;
  const resMe = await worker.fetch(request('/api/auth/me', {
    headers: { cookie: `other=bad; ${sessionCookie}; ${orderCookie}` },
  }));
  assert.equal(resMe.status, 200);

  const resLogin = await worker.fetch(request('/api/auth/login', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ identifier: 'jiyu_tester', password: 'secret-pass-123' }),
  }));
  assert.equal(resLogin.status, 200);
  const [meUrl, meInit] = proxy.mock.calls[0].arguments;
  const [loginUrl, loginInit] = proxy.mock.calls[1].arguments;
  assert.equal(meUrl.href, 'https://api.jiyuu.io.vn/api/auth/me');
  assert.equal(meInit.headers.get('cookie'), `${sessionCookie}; ${orderCookie}`);
  assert.equal(loginUrl.href, 'https://api.jiyuu.io.vn/api/auth/login');
  assert.equal(loginInit.method, 'POST');
});

test('forwards account cart and order history routes with session cookie', async t => {
  const proxy = t.mock.method(globalThis, 'fetch', async () => Response.json({ok: true}));
  const sessionCookie = `jiyu_session=12.1999999999.${'c'.repeat(64)}`;
  const resCart = await worker.fetch(request('/api/account/cart', {
    headers: { cookie: sessionCookie },
  }));
  assert.equal(resCart.status, 200);

  const resCartUpdate = await worker.fetch(request('/api/account/cart/update', {
    method: 'POST',
    headers: { 'content-type': 'application/json', cookie: sessionCookie },
    body: JSON.stringify({ action: 'add', productId: 'chatgpt-business', quantity: 1 }),
  }));
  assert.equal(resCartUpdate.status, 200);

  const resOrders = await worker.fetch(request('/api/account/orders', {
    headers: { cookie: sessionCookie },
  }));
  assert.equal(resOrders.status, 200);
  assert.equal(proxy.mock.calls.length, 3);
  assert.equal(proxy.mock.calls[0].arguments[0].href, 'https://api.jiyuu.io.vn/api/account/cart');
  assert.equal(proxy.mock.calls[1].arguments[0].href, 'https://api.jiyuu.io.vn/api/account/cart/update');
  assert.equal(proxy.mock.calls[2].arguments[0].href, 'https://api.jiyuu.io.vn/api/account/orders');
});
