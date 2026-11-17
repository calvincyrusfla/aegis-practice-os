// The firm's branding on every page. Fetches GET /api/branding once and applies it.
// The pure helpers come first and are tested in tests/js/branding.test.mjs.

const TITLE_SEPARATOR = ' · ';
const PRODUCT_NAMES = new Set(['aegis', 'aegis practice os']);

function clean(value) {
  if (value === null || value === undefined) return '';
  const s = String(value).trim();
  return s === 'null' || s === 'undefined' || s === 'None' ? '' : s;
}

function isProductName(value) {
  return PRODUCT_NAMES.has(clean(value).toLowerCase());
}

// Drops a trailing " · Aegis" (or " · Aegis Practice OS") so the firm's name can take its place.
function stripProductSuffix(page) {
  const at = page.lastIndexOf(TITLE_SEPARATOR);
  if (at < 0) return page;
  return isProductName(page.slice(at + TITLE_SEPARATOR.length)) ? page.slice(0, at).trim() : page;
}

// "<page title> · <name>". The portal passes its portal_name as the name. A page title that is only
// the product name, or ends with it, gets the name instead ("Dashboard · Aegis" -> "Dashboard · Hart").
export function composeTitle(pageTitle, name) {
  const page = clean(pageTitle);
  const suffix = clean(name);
  if (!suffix) return page;
  if (!page) return suffix;
  if (page === suffix || page.endsWith(TITLE_SEPARATOR + suffix)) return page;
  if (isProductName(page)) return suffix;
  const rest = stripProductSuffix(page);
  if (!rest) return suffix;
  return rest + TITLE_SEPARATOR + suffix;
}

// Which name goes in the title: the portal uses portal_name, other pages app_name.
export function titleName(branding, isPortal) {
  if (!branding) return '';
  return isPortal ? clean(branding.portal_name) || clean(branding.app_name) : clean(branding.app_name);
}

// Replaces a whole visible product label ("Aegis", "AEGIS", "Aegis Practice OS", "Aegis mobile").
// Only the label as a whole is matched, so firm, client or matter text is never changed.
export function replaceProductName(label, appName) {
  const name = clean(appName);
  const text = clean(label);
  if (!name || !text) return text;
  const lower = text.toLowerCase();
  if (PRODUCT_NAMES.has(lower)) return name;
  if (lower === 'aegis mobile') return name + ' mobile';
  return text;
}

export function showPoweredBy(branding) {
  return Boolean(branding) && branding.show_powered_by === true;
}

export function supportBannerText(session, locale) {
  if (!session || typeof session !== 'object') return '';
  const who = clean(session.technician_name ?? session.technician ?? session.technician_display_name);
  const until = new Date(session.expires_at ?? session.until ?? session.ends_at ?? '');
  if (!who) return '';
  const time = Number.isNaN(until.getTime())
    ? ''
    : until.toLocaleTimeString(locale, { hour: 'numeric', minute: '2-digit' });
  const tail = time ? ' until ' + time : '';
  return 'Support session: ' + who + ' can view (not change) data' + tail + '.';
}

// ---- Browser side ----

const NAME_SELECTORS = ['.titlebar__name', '.signin__panel > h1', '#m-signin-title'];
const LOGO_HOSTS = ['.titlebar', '.signin__panel', '.portal-header__who', '#sign', '#m-signin-title'];

function applyNames(doc, branding) {
  const name = clean(branding.app_name);
  if (!name) return;
  for (const node of doc.querySelectorAll(NAME_SELECTORS.join(','))) {
    const next = replaceProductName(node.textContent, name);
    if (next && next !== node.textContent) node.textContent = next;
  }
}

function applyLogo(doc, branding) {
  if (!branding.has_logo) return;
  const src = '/branding/logo' + (branding.version ? '?v=' + encodeURIComponent(branding.version) : '');
  for (const host of doc.querySelectorAll(LOGO_HOSTS.join(','))) {
    if (host.querySelector(':scope > .brand-logo')) continue;
    const img = doc.createElement('img');
    img.className = 'brand-logo';
    img.src = src;
    img.alt = '';
    img.style.maxHeight = host.id === 'm-signin-title' ? '24px' : '32px';
    img.style.maxWidth = '160px';
    img.style.objectFit = 'contain';
    img.style.verticalAlign = 'middle';
    img.style.marginRight = '8px';
    host.prepend(img);
  }
}

function applyIcon(doc, branding) {
  if (!branding.has_icon) return;
  let link = doc.querySelector('link[rel~="icon"]');
  if (!link) {
    link = doc.createElement('link');
    link.rel = 'icon';
    doc.head.append(link);
  }
  const href = '/branding/icon' + (branding.version ? '?v=' + encodeURIComponent(branding.version) : '');
  if (link.getAttribute('href') !== href) link.setAttribute('href', href);
}

function applyFooter(doc, branding) {
  const existing = doc.getElementById('powered-by');
  if (!showPoweredBy(branding)) {
    if (existing) existing.remove();
    return;
  }
  if (existing) return;
  const line = doc.createElement('p');
  line.id = 'powered-by';
  line.className = 'powered-by';
  line.textContent = 'Powered by Aegis';
  line.style.margin = '16px 0 8px';
  line.style.textAlign = 'center';
  line.style.fontSize = '0.75rem';
  line.style.opacity = '0.75';
  doc.body.append(line);
}

function applyTitle(doc, branding, isPortal) {
  const next = composeTitle(doc.title, titleName(branding, isPortal));
  if (next && next !== doc.title) doc.title = next;
}

export function applyBranding(doc, branding, isPortal = false) {
  if (!doc || !branding) return;
  applyNames(doc, branding);
  applyLogo(doc, branding);
  applyIcon(doc, branding);
  applyFooter(doc, branding);
  applyTitle(doc, branding, isPortal);
}

async function start() {
  let branding;
  try {
    const res = await fetch('/api/branding', { headers: { Accept: 'application/json' } });
    if (!res.ok) return;
    branding = await res.json();
  } catch {
    return;
  }
  const isPortal = window.location.pathname.startsWith('/portal');
  let busy = false;
  const run = () => {
    if (busy) return;
    busy = true;
    try {
      applyBranding(document, branding, isPortal);
    } finally {
      busy = false;
    }
  };
  run();
  // The screens draw themselves after load, and the portal changes its own title.
  const observer = new MutationObserver(() => {
    observer.disconnect();
    run();
    watch();
  });
  const watch = () => {
    observer.observe(document.body, { childList: true, subtree: true });
    const title = document.querySelector('title');
    if (title) observer.observe(title, { childList: true, characterData: true, subtree: true });
  };
  watch();
}

if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  start();
}
