// Save links, quotes and notes to the library from a phone.
//
// Runs as a Cloudflare Worker on tomcritchlow.com/save and /write (see write.js for the writing app). It serves one small page (page.js) and one
// endpoint that commits a Markdown file to _library/ in the site's GitHub repo. It stores nothing itself.
//
// Who can use it: Cloudflare Access sits in front of /save* and only lets one email address sign in.
// The Worker checks Access's signed token again on every request, so it fails closed if Access is
// ever switched off or misconfigured.
//
// Settings (see wrangler.toml): REPO, BRANCH, ACCESS_TEAM, ACCESS_AUD.
// Secrets (set with `wrangler secret put`): GITHUB_TOKEN (this repo only, contents read and write), ALLOWED_EMAIL.
import PAGE from './page.js';
import WRITE_PAGE from '../_tools/write/app.html';
import { handle as write } from './write.js';

const LIBRARY = '_library';
let keys = { at: 0, byId: {} };

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === '/save') return Response.redirect(url.origin + '/save/' + url.search, 302);
    if (url.pathname === '/write/') return Response.redirect(url.origin + '/write' + url.search, 302);
    const who = await signedIn(request, env);
    if (!who.ok) return text('Not signed in: ' + who.why, 403);
    if (url.pathname === '/write' || url.pathname.startsWith('/write/')) {
      return write(request, env, url, WRITE_PAGE, { github, utf8ToB64, b64ToUtf8, pageDetails, saveToLibrary: save });
    }
    if (request.method === 'GET' && url.pathname === '/save/') {
      return new Response(PAGE, { headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer' } });
    }
    if (request.method === 'POST' && url.pathname === '/save/api/save') {
      if (request.headers.get('Origin') !== url.origin) return json({ error: 'wrong origin' }, 403);
      let data;
      try { data = await request.json(); } catch (e) { return json({ error: 'not JSON' }, 400); }
      try { return json(await save(env, data)); } catch (e) { return json({ error: String(e.message || e) }, e.status || 500); }
    }
    return text('Not found', 404);
  },
};

function text(body, status) { return new Response(body, { status, headers: { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' } }); }
function json(body, status) { return new Response(JSON.stringify(body), { status: status || 200, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } }); }
function fail(message, status) { const e = new Error(message); e.status = status || 400; return e; }

// ------------------------------------------------------------------ who is asking

function b64url(s) {
  const bin = atob(s.replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}

async function signedIn(request, env) {
  if (!env.ACCESS_TEAM || !env.ACCESS_AUD || !env.ALLOWED_EMAIL) return { ok: false, why: 'the Worker is not configured' };
  const token = request.headers.get('Cf-Access-Jwt-Assertion');
  if (!token) return { ok: false, why: 'no Access token' };
  try {
    const parts = token.split('.');
    if (parts.length !== 3) throw new Error('malformed token');
    const head = JSON.parse(new TextDecoder().decode(b64url(parts[0])));
    const claims = JSON.parse(new TextDecoder().decode(b64url(parts[1])));
    const issuer = 'https://' + env.ACCESS_TEAM + '.cloudflareaccess.com';
    if (head.alg !== 'RS256') throw new Error('unexpected algorithm');
    if (Date.now() - keys.at > 3600e3 || !keys.byId[head.kid]) {
      const r = await fetch(issuer + '/cdn-cgi/access/certs');
      if (!r.ok) throw new Error('could not load Access keys');
      const byId = {};
      for (const k of (await r.json()).keys || []) byId[k.kid] = await crypto.subtle.importKey('jwk', k, { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }, false, ['verify']);
      keys = { at: Date.now(), byId };
    }
    const key = keys.byId[head.kid];
    if (!key) throw new Error('unknown signing key');
    const good = await crypto.subtle.verify('RSASSA-PKCS1-v1_5', key, b64url(parts[2]), new TextEncoder().encode(parts[0] + '.' + parts[1]));
    if (!good) throw new Error('bad signature');
    if (claims.iss !== issuer) throw new Error('wrong issuer');
    if (![].concat(claims.aud || []).includes(env.ACCESS_AUD)) throw new Error('wrong audience');
    if (!claims.exp || claims.exp * 1000 < Date.now()) throw new Error('expired');
    if (String(claims.email || '').toLowerCase() !== env.ALLOWED_EMAIL.toLowerCase()) throw new Error('not allowed');
    return { ok: true };
  } catch (e) {
    return { ok: false, why: e.message };
  }
}

// ------------------------------------------------------------------ the file

const q = (v) => JSON.stringify(v); // a JSON string is also a valid YAML double-quoted string
const clean = (v) => String(v == null ? '' : v).replace(/\r\n/g, '\n').trim();

export function slug(s, limit) {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, limit).replace(/_+$/, '') || 'untitled';
}

// "Is this the same page": scheme, www, a trailing slash and the #fragment do not count.
export function sameLink(a) {
  try {
    const u = new URL(a.trim());
    return u.hostname.toLowerCase().replace(/^www\./, '') + u.pathname.replace(/\/+$/, '') + u.search;
  } catch (e) { return a.trim(); }
}

export function newFile(d) {
  const head = ['title: ' + q(d.title)];
  if (d.url) head.push('link: ' + q(d.url));
  if (d.author) head.push('author: ' + q(d.author));
  head.push('date_saved: ' + d.date, 'tags: [' + d.tags.map(q).join(', ') + ']');
  if (d.quote) head.push('insights:', ' - ' + q(d.quote));
  return '---\n' + head.join('\n') + '\n---\n' + (d.note ? '\n' + d.note + '\n' : '');
}

// Add a quote and a note to a file saved earlier, leaving the rest of it as written.
export function addTo(file, d) {
  const m = /^---\n([\s\S]*?)\n---\n?/.exec(file);
  let head = m ? m[1].split('\n') : [], rest = m ? file.slice(m[0].length) : file, added = [];
  if (d.quote && !file.includes(q(d.quote))) {
    const item = ' - ' + q(d.quote);
    const at = head.findIndex((l) => /^insights:\s*(\[\s*\])?\s*$/.test(l));
    if (at < 0) head.push('insights:', item);
    else {
      head[at] = 'insights:';
      let end = at + 1;
      while (end < head.length && /^\s*- /.test(head[end])) end++;
      head.splice(end, 0, item);
    }
    added.push('quote');
  }
  if (d.note && !rest.includes(d.note)) { rest = (rest.trim() ? rest.replace(/\n+$/, '') + '\n' : '') + '\n' + d.note + '\n'; added.push('note'); }
  return { text: '---\n' + head.join('\n') + '\n---\n' + rest, added };
}

function linkOf(file) {
  const m = /^link:\s*(.*)$/m.exec(file);
  if (!m) return '';
  const v = m[1].trim();
  try { return v[0] === '"' ? JSON.parse(v) : v.replace(/^'|'$/g, ''); } catch (e) { return v.replace(/^"|"$/g, ''); }
}

// A link to a highlight (#:~:text=...) carries the highlighted words when the selection was short.
// Longer selections only carry their first and last words, which is not enough to rebuild the quote.
export function highlightQuote(url) {
  const m = /#:~:text=([^&]*)/.exec(url);
  if (!m) return '';
  const parts = m[1].split(',').filter((p) => p && !/-$/.test(p) && !/^-/.test(p));
  if (parts.length !== 1) return '';
  try { return decodeURIComponent(parts[0]).trim(); } catch (e) { return ''; }
}

const unescape = (s) => s.replace(/\s+/g, ' ').replace(/&amp;/g, '&').replace(/&quot;/g, '"').replace(/&#0?39;|&#x27;|&apos;/gi, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').trim();

// The page's own title and author, so a saved link does not have to be typed out. Best effort.
export async function pageDetails(url) {
  try {
    const r = await fetch(url, { headers: { 'User-Agent': 'Mozilla/5.0 (compatible; link-saver)', Accept: 'text/html' }, signal: AbortSignal.timeout(4000) });
    const page = (await r.text()).slice(0, 400000);
    const meta = (...names) => {
      for (const n of names) {
        const m = new RegExp('<meta[^>]+(?:property|name)=["\']' + n + '["\'][^>]*content=["\']([^"\']*)', 'i').exec(page) ||
          new RegExp('<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']' + n + '["\']', 'i').exec(page);
        if (m && m[1].trim() && !/^https?:\/\//i.test(m[1].trim())) return unescape(m[1]);
      }
      return '';
    };
    const t = /<title[^>]*>([\s\S]*?)<\/title>/i.exec(page);
    return { title: (meta('og:title', 'twitter:title') || (t ? unescape(t[1]) : '')).slice(0, 200), author: meta('author', 'article:author', 'og:site_name').slice(0, 120) };
  } catch (e) { return { title: '', author: '' }; }
}

// ------------------------------------------------------------------ GitHub

const utf8ToB64 = (s) => { let bin = ''; for (const b of new TextEncoder().encode(s)) bin += String.fromCharCode(b); return btoa(bin); };
const b64ToUtf8 = (s) => new TextDecoder().decode(Uint8Array.from(atob(s.replace(/\s/g, '')), (c) => c.charCodeAt(0)));

async function github(env, method, path, body) {
  const r = await fetch('https://api.github.com/repos/' + env.REPO + '/contents/' + path + (method === 'GET' ? '?ref=' + encodeURIComponent(env.BRANCH) : ''), {
    method,
    headers: { Authorization: 'Bearer ' + env.GITHUB_TOKEN, Accept: 'application/vnd.github+json', 'User-Agent': 'library-saver', 'X-GitHub-Api-Version': '2022-11-28' },
    body: body ? JSON.stringify(Object.assign({ branch: env.BRANCH }, body)) : undefined,
  });
  if (method === 'GET' && r.status === 404) return null;
  if (!r.ok) throw fail(r.status === 409 ? 'changed on GitHub' : 'GitHub said ' + r.status + (r.status === 401 || r.status === 403 ? ' (check the token)' : ''), r.status === 409 ? 409 : 502);
  return r.json();
}

export async function save(env, input) {
  if (!env.GITHUB_TOKEN || !env.REPO || !env.BRANCH) throw fail('the Worker is not configured', 500);
  const given = clean(input.url);
  const d = { url: given.replace(/#:~:text=.*$/, ''), title: clean(input.title), author: clean(input.author), quote: clean(input.quote) || highlightQuote(given), note: clean(input.note) };
  d.tags = [].concat(input.tags || []).join(',').split(',').map((t) => t.trim().toLowerCase()).filter(Boolean);
  d.date = /^\d{4}-\d{2}-\d{2}$/.test(input.date || '') ? input.date : new Date().toISOString().slice(0, 10);
  if (d.url && !/^https?:\/\//i.test(d.url)) throw fail('The link must start with http:// or https://');
  if (!d.url && !d.note && !d.quote) throw fail('Nothing to save.');
  if ((d.url + d.title + d.author + d.quote + d.note).length > 60000) throw fail('That is too long to save from here.');
  const isNote = !d.url;
  if (isNote) {
    if (!d.tags.includes('note')) d.tags.push('note');
    const first = (d.title || d.note || d.quote).split('\n')[0].trim();
    d.title = d.title || (first.length > 70 ? first.slice(0, 68).replace(/\s+\S*$/, '') + '…' : first);
  } else if (!d.title || !d.author) {
    const u = new URL(d.url), found = await pageDetails(d.url);
    d.title = d.title || found.title || (u.hostname.replace(/^www\./, '') + u.pathname);
    d.author = d.author || found.author;
  }
  const stem = isNote ? 'note_' + d.date.replace(/-/g, '') + '_' + slug(d.title, 50) : slug(d.title, 80);
  for (let n = 1; n <= 8; n++) {
    const path = LIBRARY + '/' + stem + (n > 1 ? '_' + n : '') + '.md';
    const existing = await github(env, 'GET', path);
    if (!existing) {
      await github(env, 'PUT', path, { message: 'Library: save ' + d.title, content: utf8ToB64(newFile(d)) });
      return { ok: true, created: true, path, title: d.title };
    }
    const file = b64ToUtf8(existing.content);
    if (!isNote && sameLink(linkOf(file)) === sameLink(d.url)) {
      const next = addTo(file, d);
      if (next.added.length) await github(env, 'PUT', path, { message: 'Library: add to ' + d.title, content: utf8ToB64(next.text), sha: existing.sha });
      return { ok: true, created: false, added: next.added, path, title: d.title };
    }
  }
  throw fail('Could not find a free file name.', 500);
}
