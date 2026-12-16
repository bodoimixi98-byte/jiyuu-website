const api = new Map([
  ['/api/health', 'GET'],
  ['/api/order-status', 'GET'],
  ['/api/checkout', 'POST'],
  ['/api/payos-webhook', 'POST'],
  ['/api/momo-ipn', 'POST'],
  ['/api/download', 'POST'],
  ['/api/auth/me', 'GET'],
  ['/api/auth/login', 'POST'],
  ['/api/auth/register', 'POST'],
  ['/api/auth/logout', 'POST'],
  ['/api/account/cart', 'GET'],
  ['/api/account/cart/update', 'POST'],
  ['/api/account/orders', 'GET'],
]);

function error(status, message) {
  return Response.json({error: message}, {status, headers: {'Cache-Control': 'no-store'}});
}

async function readPost(request) {
  const maxBytes = 1024 * 1024;
  if (Number(request.headers.get('content-length')) > maxBytes) return null;
  if (!request.body) return new ArrayBuffer(0);
  const reader = request.body.getReader();
  const chunks = [];
  let length = 0;
  for (;;) {
    const {value, done} = await reader.read();
    if (done) return new Blob(chunks).arrayBuffer();
    length += value.byteLength;
    if (length > maxBytes) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const local = ['localhost', '127.0.0.1'].includes(url.hostname);
    if (!local && (url.hostname === 'www.jiyuu.io.vn' || url.protocol !== 'https:')) {
      url.protocol = 'https:';
      url.host = 'jiyuu.io.vn';
      return Response.redirect(url.toString(), 308);
    }
    if (!url.pathname.startsWith('/api/')) {
      const asset = await env.ASSETS.fetch(request);
      const result = new Response(asset.body, asset);
      result.headers.set('Content-Security-Policy', "frame-ancestors 'none'; base-uri 'none'; object-src 'none'");
      result.headers.set('X-Frame-Options', 'DENY');
      result.headers.set('X-Content-Type-Options', 'nosniff');
      result.headers.set('Referrer-Policy', 'no-referrer');
      return result;
    }
    if (!local && url.hostname !== 'jiyuu.io.vn') return error(404, 'Không tìm thấy.');
    const method = api.get(url.pathname);
    if (!method) return error(404, 'Không tìm thấy.');
    if (request.method !== method) return error(405, 'Phương thức không hợp lệ.');
    if (method === 'POST' && !['/api/payos-webhook', '/api/momo-ipn'].includes(url.pathname)) {
      const origin = request.headers.get('origin');
      if ((origin && origin !== url.origin) || request.headers.get('sec-fetch-site') === 'cross-site') {
        return error(403, 'Nguồn yêu cầu không hợp lệ.');
      }
    }

    const headers = new Headers();
    for (const name of ['content-type', 'user-agent']) {
      if (request.headers.has(name)) headers.set(name, request.headers.get(name));
    }
    const cookies = (request.headers.get('cookie') || '').split(/;\s*/)
      .filter(value => /^jiyu_(?:(?:order|dl)_\d{1,15}=[a-f0-9]{48,64}|session=\d{1,10}\.\d{1,12}\.[a-f0-9]{64})$/.test(value));
    if (cookies.length) headers.set('cookie', cookies.join('; '));
    const target = new URL(url.pathname, local ? 'http://127.0.0.1:149' : 'https://api.jiyuu.io.vn');
    if (local && env?.TEST_API_PORT) target.port = env.TEST_API_PORT;
    if (url.pathname === '/api/order-status') {
      target.searchParams.set('orderCode', url.searchParams.get('orderCode') || '');
    }
    try {
      // A fixed-length body lets cloudflared forward the POST to Python's HTTP handler.
      const body = method === 'POST' ? await readPost(request) : undefined;
      if (body === null) return error(413, 'Dữ liệu gửi lên quá lớn.');
      const response = await fetch(target, {
        method, headers, body, redirect: 'manual',
      });
      if (response.status < 300 || (response.status >= 400 && response.status < 500)) {
        const result = new Response(response.body, response);
        result.headers.set('Cache-Control', 'private, no-store');
        return result;
      }
    } catch {
      // The Windows PC or tunnel may be offline. Keep the static storefront available.
    }
    return error(503, 'Máy chủ tạm ngừng. Vui lòng liên hệ Jiyu.');
  },
};
