/* ==========================================================================
   JIYU · JAVASCRIPT DÙNG CHUNG CHO TOÀN BỘ 3 TRANG
   Gồm: chọn phần tử, menu điện thoại, giỏ hàng tạm, đồng bộ tài khoản, payOS.
   ========================================================================== */

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const nav = $('#nav');
const menu = $('.menu-button');

// Kiểm tra trang đang chạy trên máy chủ (HTTPS hoặc localhost) để gọi được API
const isLocalServer = location.protocol === 'http:' && (location.hostname === 'localhost' || location.hostname === '127.0.0.1');
const canReachServer = location.protocol === 'https:' || isLocalServer;
const GUEST_CART_KEY = 'jiyu_guest_cart';
let currentUser = null;

// --- 1. Đóng/mở menu trên điện thoại ---
function setMenu(open) {
  if (!nav || !menu) return;
  nav.classList.toggle('open', open);
  menu.setAttribute('aria-expanded', String(open));
  menu.setAttribute('aria-label', open ? 'Đóng danh mục' : 'Mở danh mục');
  menu.querySelector('use').setAttribute('href', open ? '#close' : '#menu');
}
if (menu) menu.onclick = () => setMenu(!nav.classList.contains('open'));
document.addEventListener('click', e => { if (menu && !menu.contains(e.target)) setMenu(false); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && nav && nav.classList.contains('open')) { setMenu(false); menu.focus(); } });

// --- 2. Định dạng tiền tệ, ngày giờ & kiểm tra link payOS an toàn ---
function formatVnd(amount) { return Number(amount || 0).toLocaleString('vi-VN') + '₫'; }
function formatDate(ts) { return ts ? new Date(Number(ts) * 1000).toLocaleString('vi-VN') : '—'; }

function safeCheckoutUrl(rawUrl, method) {
  let url;
  try { url = new URL(rawUrl, location.origin); } catch { return ''; }
  if (url.username || url.password) return '';
  if (method === 'momo') {
    return ['https://payment.momo.vn', 'https://test-payment.momo.vn'].includes(url.origin)
      && url.pathname.startsWith('/v2/gateway/') ? url.href : '';
  }
  if (method && method !== 'payos') return '';
  const isPayOS = url.protocol === 'https:' && /(^|\.)payos\.vn$/.test(url.hostname);
  const isLocalMock = isLocalServer && url.origin === location.origin && url.pathname.startsWith('/mock-payos');
  return (isPayOS || isLocalMock) ? url.href : '';
}

async function copyOrderMessage(textarea, statusEl) {
  let ok = false;
  try { await navigator.clipboard.writeText(textarea.value); ok = true; }
  catch {
    textarea.focus(); textarea.select();
    try { ok = document.execCommand('copy'); } catch {}
  }
  statusEl.textContent = ok ? 'Đã sao chép. Chọn Facebook hoặc Zalo để gửi lời nhắn.' : 'Chọn và sao chép nội dung trong khung trên.';
}

// --- 3. Giỏ hàng tạm (localStorage) & cập nhật số trên thanh menu ---
function readGuestCart() {
  try {
    const raw = JSON.parse(localStorage.getItem(GUEST_CART_KEY) || '[]');
    return Array.isArray(raw) ? raw.filter(it => it && it.productId && Number(it.quantity) > 0) : [];
  } catch { return []; }
}

function updateCartBadge(count) {
  const n = Math.max(0, Number(count || 0));
  const link = $('#nav-cart-link');
  const badge = $('#nav-cart-badge');
  if (badge) {
    badge.textContent = String(n);
    badge.classList.toggle('has-items', n > 0);
  }
  if (link) link.setAttribute('aria-label', n > 0 ? `Giỏ hàng (${n} sản phẩm)` : 'Giỏ hàng');
}

function syncGuestCartBadge() {
  updateCartBadge(readGuestCart().reduce((s, it) => s + Number(it.quantity || 1), 0));
}

// Thêm sản phẩm vào giỏ (lưu lên tài khoản nếu đã đăng nhập, hoặc lưu tạm nếu chưa đăng nhập)
async function addProductToCart(productId, title, feedbackEl) {
  const showLink = (msg, linkText) => {
    if (!feedbackEl) return;
    feedbackEl.hidden = false;
    const a = document.createElement('a');
    a.href = '/dang-nhap.html#gio-hang';
    a.style.cssText = 'color:var(--hover);font-weight:700;text-decoration:underline';
    a.textContent = linkText;
    feedbackEl.replaceChildren(document.createTextNode(msg + ' '), a);
  };

  if (currentUser && canReachServer) {
    try {
      const res = await fetch('/api/account/cart/update', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'add', productId, quantity: 1 })
      });
      if (res.ok) {
        const data = await res.json();
        updateCartBadge(Number(data.totalQuantity || 0));
        showLink(`Đã lưu "${title}" vào giỏ hàng tài khoản.`, 'Xem giỏ hàng →');
        return;
      }
    } catch {}
  }

  const items = readGuestCart();
  const hit = items.find(it => it.productId === productId);
  if (hit) { if (productId !== 'aot3-mod') hit.quantity = Math.min(20, Number(hit.quantity || 1) + 1); }
  else items.push({ productId, quantity: 1 });
  try { localStorage.setItem(GUEST_CART_KEY, JSON.stringify(items)); } catch {}
  syncGuestCartBadge();
  showLink(`Đã thêm "${title}" vào giỏ tạm.`, 'Đăng nhập để lưu & thanh toán →');
}

// --- 4. Đồng bộ trạng thái đăng nhập & tự gộp giỏ hàng tạm vào tài khoản ---
async function syncAuthAndCart(onReady) {
  syncGuestCartBadge();
  const navAuth = $('#nav-auth-link');
  if (!canReachServer) { if (onReady) onReady(null); return; }
  try {
    const res = await fetch('/api/auth/me', { cache: 'no-store', headers: { Accept: 'application/json' } });
    if (!res.ok) { if (onReady) onReady(null); return; }
    const data = await res.json();
    currentUser = (data.authenticated && data.user) ? data.user : null;
    const navAuthLabel = $('#nav-auth-label') || navAuth;
    if (navAuthLabel) navAuthLabel.textContent = currentUser ? currentUser.username : 'Đăng nhập';
    if (navAuth) navAuth.title = currentUser ? ('Tài khoản: ' + currentUser.email) : '';
    if (currentUser) {
      const coEmail = $('#co-email');
      if (coEmail && !coEmail.value && currentUser.email) coEmail.value = currentUser.email;
      const guestItems = readGuestCart();
      if (guestItems.length) {
        const mRes = await fetch('/api/account/cart/update', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'merge', items: guestItems })
        });
        if (mRes.ok) {
          try { localStorage.removeItem(GUEST_CART_KEY); } catch {}
          updateCartBadge(Number((await mRes.json()).totalQuantity || 0));
        }
      } else {
        const cRes = await fetch('/api/account/cart', { cache: 'no-store' });
        if (cRes.ok) updateCartBadge(Number((await cRes.json()).totalQuantity || 0));
      }
    }
    if (onReady) onReady(currentUser);
  } catch { if (onReady) onReady(null); }
}

// --- 5. Các kênh đang mở trên máy chủ, dùng chung cho mua ngay và giỏ hàng ---
const localMethods = ['klb', 'tcb', 'momo_wallet'];
const paymentOptions = {
  klb: ['KienlongBank', 'Quét VietQR hoặc sao chép thông tin để chuyển khoản trực tiếp.'],
  tcb: ['Techcombank', 'Quét VietQR hoặc sao chép thông tin để chuyển khoản trực tiếp.'],
  momo_wallet: ['Ví MoMo', 'Quét mã QR hoặc chuyển tới số ví và ghi đúng mã đơn trong lời nhắn.'],
  momo: ['Ví MoMo', 'Mở trang thanh toán MoMo để quét mã QR hoặc thanh toán bằng ví.'],
  payos: ['Ngân hàng qua payOS', 'Quét VietQR trên trang payOS. Hệ thống tự động kiểm tra giao dịch.']
};

function selectedMethod() {
  return $('input[name="co_method"]:checked')?.value || '';
}

function updateMethodUI() {
  const method = selectedMethod();
  const button = $('#co-submit') || $('#cart-pay-btn');
  const direct = method === 'direct';
  $$('.co-method').forEach(label => label.classList.toggle('is-selected', label.querySelector('input').checked));
  if ($('#co-direct-box')) {
    $('#co-direct-box').hidden = !direct;
    if (direct) $('#co-copy-msg').value = buildDirectMsg();
  }
  button.hidden = direct;
  button.disabled = !method || direct;
  button.textContent = method === 'payos' ? 'Thanh toán'
    : method === 'momo' ? 'Thanh toán'
    : method ? 'Xem thông tin chuyển tiền' : 'Chưa có kênh thanh toán';
}

async function setupPaymentMethods() {
  const box = $('#payment-methods');
  let methods = [];
  try {
    if (canReachServer) {
      const res = await fetch('/api/health', { cache: 'no-store' });
      if (res.ok) {
        const data = await res.json();
        methods = Array.isArray(data.paymentMethods) ? data.paymentMethods : (data.payosConfigured ? ['payos'] : []);
      }
    }
  } catch {}
  const enabled = Object.keys(paymentOptions).filter(key => methods.includes(key));
  box.insertAdjacentHTML('afterbegin', enabled.map(key => {
    const [title, description] = paymentOptions[key];
    return `<label class="co-method" id="co-method-${key}">
      <span class="co-method-head">
        <input type="radio" name="co_method" value="${key}">
        <span>${title}</span><span class="co-badge">${localMethods.includes(key) ? (key === 'momo_wallet' ? 'QR MoMo' : 'VietQR') : 'Tự động'}</span>
      </span>
      <span class="co-method-desc">${description}</span>
    </label>`;
  }).join(''));
  const first = box.querySelector('input');
  if (first && !selectedMethod()) first.checked = true;
  const availability = $('#availability');
  if (availability) availability.textContent = enabled.length
    ? enabled.map(key => paymentOptions[key][0]).join(' · ')
    : 'Bạn có thể đặt mua qua Facebook hoặc Zalo.';
  if (!first) $('#cart-status').textContent = 'Vui lòng liên hệ Jiyu qua Facebook hoặc Zalo để được hỗ trợ.';
  box.onchange = updateMethodUI;
  updateMethodUI();
}

function setupProductCheckout(getProduct) {
  const form = $('#co-form');
  form.oninput = () => {
    if (!$('#co-direct-box').hidden) $('#co-copy-msg').value = buildDirectMsg();
  };
  $('#co-copy-btn').onclick = () => copyOrderMessage($('#co-copy-msg'), $('#co-copy-status'));
  form.onsubmit = async e => {
    e.preventDefault();
    const product = getProduct();
    if (!product) return;
    await submitCheckout({
      productId: product.id,
      email: $('#co-email').value.trim(),
      phone: $('#co-phone').value.trim(),
      note: $('#co-note').value.trim()
    }, $('#co-status'), $('#co-submit'));
  };
  setupPaymentMethods();
}

async function submitCheckout(payload, statusEl, buttonEl) {
  const paymentMethod = selectedMethod();
  if (buttonEl.disabled || !Object.hasOwn(paymentOptions, paymentMethod)) return;
  if (buttonEl) buttonEl.disabled = true;
  if (statusEl) { statusEl.classList.remove('is-err'); statusEl.textContent = 'Đang tạo đơn hàng…'; }
  try {
    const res = await fetch('/api/checkout', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...payload, paymentMethod })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Không thể tạo đơn hàng. Hãy liên hệ Jiyu để được hỗ trợ.');
    if (data.paymentMethod !== paymentMethod && !(paymentMethod === 'payos' && !data.paymentMethod)) {
      throw new Error('Kênh thanh toán chưa đồng bộ. Vui lòng liên hệ Jiyu.');
    }
    if (localMethods.includes(paymentMethod) && Number.isSafeInteger(data.orderCode)) {
      location.assign('/?don=chuyen&orderCode=' + data.orderCode);
      return;
    }
    const safeUrl = safeCheckoutUrl(data.checkoutUrl, paymentMethod);
    if (!safeUrl) throw new Error('Liên kết thanh toán không hợp lệ.');
    location.assign(safeUrl);
  } catch (err) {
    if (statusEl) {
      statusEl.classList.add('is-err');
      statusEl.textContent = (err instanceof SyntaxError || err instanceof TypeError)
        ? 'Chưa kết nối được với cửa hàng. Hãy thử lại sau.' : err.message;
    }
  } finally {
    if (buttonEl) buttonEl.disabled = false;
  }
}

// --- 6. Bộ dựng thẻ sản phẩm tone xanh ngọc dùng chung (Trang chủ & Tài khoản AI) ---
function escHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function renderProductCards(containerEl, products, handlers) {
  if (!containerEl) return;
  if (!products.length) {
    containerEl.innerHTML = '<div class="empty-box" style="grid-column:1/-1"><p>Đang cập nhật sản phẩm…</p></div>';
    return;
  }
  containerEl.innerHTML = products.map(p => {
    const tags = Array.isArray(p.tags) ? p.tags : [];
    const tagsHtml = tags.length
      ? `<div class="catalog-tags">${tags.slice(0, 3).map(t => `<span class="catalog-tag">${escHtml(t)}</span>`).join('')}</div>`
      : '';
    const prefix = p.pricePrefix ? `<span class="price-prefix">${escHtml(p.pricePrefix)}</span>` : '';
    const buyId = (handlers && handlers.includeBuyId && p.id === 'aot3-mod') ? ' id="buy"' : '';
    return `
      <article class="catalog-card">
        <button type="button" class="catalog-trigger" data-preview="${escHtml(p.id)}">
          <div class="catalog-thumb"><img src="${escHtml(p.image || '')}" alt="${escHtml(p.title)}" loading="lazy"></div>
          <div class="catalog-body">
            <h2 class="catalog-title">${escHtml(p.title)}</h2>
            <p class="catalog-price">${prefix}<strong>${escHtml(p.price || formatVnd(p.amount))}</strong></p>
            ${tagsHtml}
          </div>
        </button>
        <div class="catalog-actions">
          <button type="button" class="catalog-btn catalog-btn-buy"${buyId} data-buy="${escHtml(p.id)}">Mua ngay</button>
          <button type="button" class="catalog-btn catalog-btn-cart" data-cart="${escHtml(p.id)}">+ Giỏ hàng</button>
        </div>
      </article>`;
  }).join('');

  containerEl.querySelectorAll('[data-preview]').forEach(btn => {
    btn.onclick = () => {
      const hit = products.find(x => x.id === btn.dataset.preview);
      if (!hit) return;
      if (handlers && handlers.onPreview) handlers.onPreview(hit);
      else if (handlers && handlers.onBuy) handlers.onBuy(hit);
    };
  });
  containerEl.querySelectorAll('[data-buy]').forEach(btn => {
    btn.onclick = () => {
      const hit = products.find(x => x.id === btn.dataset.buy);
      if (hit && handlers && handlers.onBuy) handlers.onBuy(hit);
    };
  });
  containerEl.querySelectorAll('[data-cart]').forEach(btn => {
    btn.onclick = () => {
      const hit = products.find(x => x.id === btn.dataset.cart);
      if (hit && handlers && handlers.onCart) handlers.onCart(hit);
    };
  });
}

// --- 7. Mở khung chi tiết sản phẩm (Game: Cốt truyện & Lối chơi | AI: Quyền lợi) ---
function openProductDetailView(product, opts) {
  const detailView = $('#product-detail-view');
  if (!detailView || !product) return;
  const listView = opts && opts.listView;
  const slides = (product.id === 'aot3-mod' && opts && Array.isArray(opts.slides)) ? opts.slides : [];
  let idx = 0;

  if (listView) listView.hidden = true;
  if ($('#checkout-view')) $('#checkout-view').hidden = true;
  detailView.hidden = false;

  const isGame = (product.category || 'ai') === 'mod';
  $('#pd-eyebrow').querySelector('span').textContent = isGame ? 'Game & Mod Việt Hóa · Jiyu' : 'Tài khoản AI Pro · Jiyu';
  $('#pd-title').textContent = product.title || '';
  $('#pd-note').textContent = product.note || (isGame ? 'Bản Việt hóa chỉn chu cho PC, đóng dấu bản quyền riêng theo đơn hàng.' : 'Tài khoản bản quyền chính chủ, kích hoạt nhanh và bảo hành trọn gói.');
  $('#pd-price').textContent = product.price || formatVnd(product.amount);

  const tags = Array.isArray(product.tags) ? product.tags : [];
  $('#pd-tags').innerHTML = tags.map(t => `<span class="catalog-tag">${escHtml(t)}</span>`).join('');

  const showMedia = (n) => {
    if (slides.length) {
      idx = (n + slides.length) % slides.length;
      $('#pd-img').src = slides[idx].src;
      $('#pd-img').alt = slides[idx].alt || product.title;
      $('#pd-pos').textContent = `${idx + 1} / ${slides.length}`;
    } else {
      $('#pd-img').src = product.image || '';
      $('#pd-img').alt = product.title || '';
    }
  };
  const hasSlides = slides.length > 1;
  $('#pd-prev').hidden = !hasSlides;
  $('#pd-next').hidden = !hasSlides;
  $('#pd-counter').hidden = !hasSlides;
  $('#pd-prev').onclick = () => showMedia(idx - 1);
  $('#pd-next').onclick = () => showMedia(idx + 1);
  showMedia(0);

  if (isGame) {
    $('#pd-main-heading').textContent = 'Thông tin chi tiết về Game & Bản Việt Hóa';
    const overview = product.overview || product.note || 'Bản Mod Việt hóa hoàn chỉnh dành cho PC, dịch đầy đủ giao diện, lời thoại và hướng dẫn giúp trải nghiệm trọn vẹn tựa game.';
    const story = product.story || 'Trải nghiệm cốt truyện hấp dẫn được Việt hóa chỉn chu giúp bạn nắm trọn từng tình tiết và lời thoại nhân vật.';
    const gameplay = product.gameplay || 'Lối chơi hành động nhập vai cuốn hút, hỗ trợ đầy đủ giao diện, kỹ năng và hướng dẫn tiếng Việt trên PC.';
    const req = product.requirements || 'Tương thích Windows PC. Cần có sẵn game gốc; tải tệp cài đặt ngay sau khi thanh toán và được Jiyu hỗ trợ cài đặt khi cần.';
    $('#pd-main-content').innerHTML = `
      <div class="pd-block"><h3>Tổng quan sản phẩm</h3><p>${escHtml(overview)}</p></div>
      <div class="pd-block"><h3>Cốt truyện</h3><p>${escHtml(story)}</p></div>
      <div class="pd-block"><h3>Lối chơi &amp; Cơ chế nổi bật</h3><p>${escHtml(gameplay)}</p></div>
      <div class="pd-block"><h3>Yêu cầu &amp; Hình thức nhận</h3><p>${escHtml(req)}</p></div>`;
  } else {
    $('#pd-main-heading').textContent = 'Thông số gói AI, Mô hình, Quota & Quyền lợi';
    const isGpt = /chatgpt|gpt/i.test(product.id + ' ' + product.title);
    const overview = product.overview || (isGpt
      ? 'Gói ChatGPT Business chính chủ cung cấp không gian làm việc (Workspace) riêng biệt cho cá nhân hoặc nhóm làm việc: viết nội dung, lập trình, dịch thuật, phân tích Excel/PDF và xử lý tác vụ chuyên sâu.'
      : 'Tài khoản AI Pro bản quyền chính chủ giúp tăng tốc học tập, lập trình, nghiên cứu và sáng tạo nội dung với các mô hình AI hàng đầu.');
    const models = (Array.isArray(product.models) && product.models.length) ? product.models : (isGpt
      ? ['GPT-4o / GPT-4.5 / GPT-5 (theo đợt OpenAI)', 'Mô hình suy luận o3 / o4-mini', 'Deep Research (nghiên cứu sâu)', 'Canvas & Tạo ảnh AI', 'Phân tích dữ liệu Python/Excel', 'Custom GPTs & Tìm kiếm Web']
      : ['Các mô hình AI Pro mới nhất', 'Tìm kiếm & phân tích tài liệu', 'Hỗ trợ tạo mã nguồn & nội dung chuyên sâu']);
    const quota = product.quota || (isGpt
      ? 'Hạn mức (Quota) tin nhắn cao hơn bản Free và Plus rõ rệt trên cả mô hình chuẩn lẫn mô hình suy luận. Toàn bộ dữ liệu hội thoại trong gói Business được OpenAI cam kết KHÔNG dùng để huấn luyện mô hình; lịch sử chat riêng tư tuyệt đối, đăng nhập ổn định trên Web, PC (Windows/macOS) và điện thoại.'
      : 'Hạn mức sử dụng cao theo đúng chuẩn gói trả phí chính chủ, tốc độ phản hồi ưu tiên kể cả giờ cao điểm, đăng nhập ổn định trên đa thiết bị.');
    const delivery = product.delivery || 'Nâng cấp trực tiếp qua email chính chủ của bạn hoặc cấp tài khoản sạch riêng tư. Hỗ trợ hướng dẫn sử dụng và bảo hành đầy đủ suốt thời gian gói.';
    const benefits = (Array.isArray(product.benefits) && product.benefits.length) ? product.benefits : [
      'Không gian làm việc riêng tư, bảo mật dữ liệu và lịch sử hội thoại.',
      'Mở khóa đầy đủ mô hình & công cụ cao cấp phục vụ học tập, code, làm việc.',
      'Nâng cấp / bàn giao nhanh qua email sau khi thanh toán thành công.',
      'Bảo hành trọn thời gian gói đã mua — lỗi xử lý hoặc cấp lại nhanh qua Zalo / Facebook.'
    ];
    $('#pd-main-content').innerHTML = `
      <div class="pd-block"><h3>Tài khoản dùng để làm gì?</h3><p>${escHtml(overview)}</p></div>
      <div class="pd-block"><h3>Mô hình &amp; Công cụ được mở khóa</h3><div class="pd-model-list">${models.map(m => `<span class="pd-model-chip">${escHtml(m)}</span>`).join('')}</div></div>
      <div class="pd-block"><h3>Quota (Hạn mức) &amp; Quyền riêng tư</h3><p>${escHtml(quota)}</p></div>
      <div class="pd-block"><h3>Hình thức bàn giao &amp; Quyền lợi</h3><p style="margin-bottom:10px">${escHtml(delivery)}</p><ul class="pd-perks">${benefits.map(b => `<li><svg><use href="#check"/></svg><span>${escHtml(b)}</span></li>`).join('')}</ul></div>`;
  }

  $('#pd-feedback').hidden = true;
  $('#pd-back').onclick = () => {
    detailView.hidden = true;
    if (listView) listView.hidden = false;
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };
  $('#pd-buy').onclick = () => {
    detailView.hidden = true;
    if (opts && opts.onBuy) opts.onBuy(product);
  };
  $('#pd-cart').onclick = () => addProductToCart(product.id, product.title, $('#pd-feedback'));
  window.scrollTo({ top: 0, behavior: 'smooth' });
}
