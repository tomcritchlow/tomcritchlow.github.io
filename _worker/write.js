// The writing app at tomcritchlow.com/write. The page is app.html; these are its endpoints.
// Drafts are read from and committed to wiki/drafts/ in the GitHub repo.
// Every save is a commit, so the page saves when you pause rather than as you type.
const DRAFTS = 'wiki/drafts', POSTS = '_posts', IMAGES = 'images', SITE = 'https://tomcritchlow.com';
const FM = /^---\n([\s\S]*?)\n---\n?/;

const json = (body, status) => new Response(JSON.stringify(body), { status: status || 200, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } });
const fail = (message, status) => Object.assign(new Error(message), { status: status || 400 });
const slugify = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 70).replace(/-+$/, '') || 'untitled';
const words = (s) => s.split(/\s+/).filter(Boolean).length;

function draftPath(path) {
  if (!/^wiki\/drafts\/[^\/]+\.md$/.test(path || '') || path.includes('..')) throw fail('not an editable draft: ' + path);
  return path;
}

// ------------------------------------------------------------------ front matter

function unquote(v) {
  v = v.trim();
  if (v.length > 1 && v[0] === '"' && v.endsWith('"')) { try { return JSON.parse(v); } catch (e) { return v.slice(1, -1); } }
  if (v.length > 1 && v[0] === "'" && v.endsWith("'")) return v.slice(1, -1).replace(/''/g, "'");
  return v;
}
const quote = (v) => (/^[A-Za-z0-9][^:#\n"']*$/.test(v) && !v.endsWith(' ') ? v : JSON.stringify(v));

export function readDoc(text) {
  text = text.replace(/\r\n/g, '\n');
  const m = FM.exec(text), meta = {}, extra = [];
  for (const line of (m ? m[1] : '').split('\n')) {
    const k = /^(title|subtitle):\s*(.*)$/.exec(line);
    if (k) meta[k[1]] = unquote(k[2]); else if (line.trim()) extra.push(line);
  }
  return { title: meta.title || '', subtitle: meta.subtitle || '', extra, body: (m ? text.slice(m[0].length) : text).replace(/^\n+/, '') };
}

export function writeDoc(d) {
  const head = ['title: ' + quote(d.title)];
  if (d.subtitle) head.push('subtitle: ' + quote(d.subtitle));
  const extra = d.extra.some((l) => l.startsWith('layout:')) ? d.extra : d.extra.concat(['layout: blog']);
  return '---\n' + head.concat(extra).join('\n') + '\n---\n\n' + d.body.replace(/\n+$/, '') + '\n';
}

// ------------------------------------------------------------------ library (read from the site's own /library.json)

const esc = (s, attr) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, attr ? '&quot;' : '"');
const host = (u) => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch (e) { return ''; } };

export function quoteback(item, text) {
  const paras = text.trim().split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
  let foot = esc(item.author);
  if (item.url) foot += (foot ? ' ' : '') + '<cite><a href="' + esc(item.url, true) + '">' + esc(item.url) + '</a></cite>';
  return '<blockquote class="quoteback" data-title="' + esc(item.title, true) + '" data-author="' + esc(item.author, true) + '"' + (item.url ? ' cite="' + esc(item.url, true) + '"' : '') + '>\n' +
    paras.map((p) => '<p>' + esc(p) + '</p>').join('\n') + '\n<footer>' + foot + '</footer>\n</blockquote>';
}

let lib = { at: 0, items: [] };
async function library() {
  if (Date.now() - lib.at < 60000 && lib.items.length) return lib.items;
  const r = await fetch(SITE + '/library.json', { cf: { cacheTtl: 30 } });
  if (!r.ok) throw fail('The library could not be loaded from the site (' + r.status + ').', 502);
  const items = (await r.json()).filter((e) => e.t !== undefined || e.u).map((e) => {
    const url = e.u || '', title = e.t || (url ? host(url) + new URL(url).pathname : 'Untitled');
    const it = { id: e.s ? 'saved:' + e.s : url, url, domain: host(url), author: e.a || '', kind: e.s ? 'saved' : 'cited', date: e.d || '', tags: e.g || [], path: e.s ? '_library/' + e.s + '.md' : '',
      title, saved: !!e.s, note: e.n || '', cited_in: new Array(e.c || 0).fill({}), hidden: !!e.x, quotes: (e.q || []).filter(Boolean) };
    it.hay = [title, it.author, it.domain, url, it.note, it.quotes.join(' ')].concat(it.tags.map((t) => 'tag:' + t)).join(' ').toLowerCase();
    return it;
  }).sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0));
  lib = { at: Date.now(), items };
  return items;
}

async function searchLibrary(q, quotesOnly) {
  const terms = q.toLowerCase().split(/\s+/).filter(Boolean);
  const found = (await library()).filter((it) => terms.every((w) => it.hay.includes(w)) && (it.quotes.length || !quotesOnly) && (terms.length || !it.hidden));
  return { total: found.length, pending: 0, items: found.slice(0, 40).map((it) => ({
    id: it.id, url: it.url, domain: it.domain, author: it.author, kind: it.kind, date: it.date, tags: it.tags, path: it.path, title: it.title, saved: it.saved, note: it.note, cited_in: it.cited_in,
    link_markdown: it.url ? '[' + it.title.replace(/\[/g, '(').replace(/\]/g, ')') + '](' + it.url + ')' : it.title,
    quotes: it.quotes.map((text) => ({ text, quoteback: quoteback(it, text) })) })) };
}

// ------------------------------------------------------------------ the endpoints

export async function handle(request, env, url, page, h) {
  const path = url.pathname.replace(/^\/write/, '') || '/';
  if (request.method === 'GET' && path === '/') {
    const config = JSON.stringify({ base: '/write', token: '', hosted: true });
    return new Response(page.replace('__CONFIG__', () => config), { headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer' } });
  }
  const q = (name) => url.searchParams.get(name) || '';
  try {
    if (request.method === 'GET') {
      if (path === '/api/list') return json(await list(env, h));
      if (path === '/api/doc' || path === '/api/stat') {
        const f = await h.github(env, 'GET', draftPath(q('path')));
        if (!f) throw fail('That draft no longer exists.', 404);
        return json(path === '/api/stat' ? { rev: f.sha } : Object.assign(readDoc(h.b64ToUtf8(f.content)), { rev: f.sha, extra: undefined }));
      }
      if (path === '/api/library') return json(await searchLibrary(q('q'), q('quotes') === '1'));
      if (path === '/api/details') return json(await h.pageDetails(q('url')));
      return json({ error: 'unknown' }, 404);
    }
    if (request.method !== 'POST') return json({ error: 'unknown' }, 404);
    if (request.headers.get('Origin') !== url.origin) return json({ error: 'wrong origin' }, 403);
    if (path === '/api/image') return json(await image(env, h, q('name') || 'image.png', await request.arrayBuffer()));
    const data = await request.json().catch(() => ({}));
    if (path === '/api/save') return json(await save(env, h, data));
    if (path === '/api/new') return json(await create(env, h, data));
    if (path === '/api/publish') return json(await publish(env, h, data));
    if (path === '/api/library/save') { const r = await h.saveToLibrary(env, data); lib.at = 0; return json(r); }
    if (path === '/api/library/sync') return json({ ok: true, count: 0, log: 'Saved items go to the site on their own from here.' });
    return json({ error: 'unknown' }, 404);
  } catch (e) {
    return json({ error: String(e.message || e) }, e.status || 500);
  }
}

// One request for every draft's text, so the list can show titles and word counts.
async function list(env, h) {
  const [owner, name] = env.REPO.split('/');
  const r = await fetch('https://api.github.com/graphql', {
    method: 'POST', headers: { Authorization: 'Bearer ' + env.GITHUB_TOKEN, 'User-Agent': 'library-saver', 'Content-Type': 'application/json' },
    body: JSON.stringify({ query: 'query($o:String!,$n:String!,$e:String!){repository(owner:$o,name:$n){object(expression:$e){... on Tree{entries{name object{... on Blob{text}}}}}}}', variables: { o: owner, n: name, e: env.BRANCH + ':' + DRAFTS } }),
  });
  const body = r.ok ? await r.json() : null;
  const entries = body && body.data && body.data.repository && body.data.repository.object ? body.data.repository.object.entries : null;
  if (!entries) throw fail('GitHub did not return the drafts (' + r.status + ').', 502);
  const drafts = entries.filter((e) => e.name.endsWith('.md') && e.object && typeof e.object.text === 'string').map((e) => {
    const d = readDoc(e.object.text);
    return { path: DRAFTS + '/' + e.name, title: d.title || 'Untitled', subtitle: d.subtitle, words: words(d.body), mtime: null };
  }).sort((a, b) => (a.path < b.path ? 1 : -1)); // file names start with the date, so this is newest first
  return { drafts, posts: [], branch: env.BRANCH };
}

async function save(env, h, data) {
  const path = draftPath(data.path), now = await h.github(env, 'GET', path);
  if (!now) throw fail('That draft no longer exists.', 404);
  if (!data.force && data.rev && now.sha !== data.rev) throw fail('changed on GitHub', 409);
  const old = readDoc(h.b64ToUtf8(now.content));
  const text = writeDoc({ title: data.title || '', subtitle: data.subtitle || '', extra: old.extra, body: data.body || '' });
  if (text === h.b64ToUtf8(now.content).replace(/\r\n/g, '\n')) return { ok: true, rev: now.sha }; // nothing changed: no empty commit
  const r = await h.github(env, 'PUT', path, { message: 'Draft: ' + (data.title || path.split('/').pop()), content: h.utf8ToB64(text), sha: now.sha });
  return { ok: true, rev: r.content.sha };
}

const validDate = (d) => (/^\d{4}-\d{2}-\d{2}$/.test(d || '') ? d : new Date().toISOString().slice(0, 10));

async function create(env, h, data) {
  if (!(data.title || '').trim() && !(data.body || '').trim()) throw fail('Nothing to save yet.'); // no empty files
  const title = (data.title || '').trim(), stem = validDate(data.date) + '-' + slugify(title);
  for (let n = 1; n <= 8; n++) {
    const path = DRAFTS + '/' + stem + (n > 1 ? '-' + n : '') + '.md';
    if (await h.github(env, 'GET', path)) continue;
    const r = await h.github(env, 'PUT', path, { message: 'Draft: ' + (title || 'an untitled draft'), content: h.utf8ToB64(writeDoc({ title, subtitle: (data.subtitle || '').trim(), extra: ['layout: blog'], body: data.body || '' })) });
    return { path, rev: r.content.sha };
  }
  throw fail('Could not find a free file name.', 500);
}

async function image(env, h, name, bytes) {
  if (bytes.byteLength > 12 * 1024 * 1024) throw fail('That image is too large (12 MB at most).', 413);
  const dot = name.lastIndexOf('.'), ext = (dot > 0 ? name.slice(dot) : '').toLowerCase();
  if (!['.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg'].includes(ext)) throw fail('not an image');
  let stem = name.slice(0, dot).replace(/^.*[\/\\]/, '');
  stem = stem && stem !== 'image' ? slugify(stem) : new Date().toISOString().slice(0, 19).replace(/[T:]/g, '-');
  let bin = ''; const u8 = new Uint8Array(bytes);
  for (let i = 0; i < u8.length; i += 0x8000) bin += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
  for (let n = 1; n <= 8; n++) {
    const path = IMAGES + '/' + stem + (n > 1 ? '-' + n : '') + ext;
    if (await h.github(env, 'GET', path)) continue;
    await h.github(env, 'PUT', path, { message: 'Image: ' + path.split('/').pop(), content: btoa(bin) });
    return { path: '/' + path };
  }
  throw fail('Could not find a free file name.', 500);
}

// Publishing is two commits: the post appears in _posts/, then the draft is removed.
async function publish(env, h, data) {
  const path = draftPath(data.path), date = data.date || '', slug = data.slug || '';
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(slug)) return { ok: false, log: 'The date must look like 2026-01-31 and the address may only use a-z, 0-9 and hyphens.' };
  const dest = POSTS + '/' + date + '-' + slug + '.md';
  if (await h.github(env, 'GET', dest)) return { ok: false, log: dest + ' already exists.' };
  const draft = await h.github(env, 'GET', path);
  if (!draft) return { ok: false, log: 'That draft no longer exists.' };
  const doc = readDoc(h.b64ToUtf8(draft.content));
  if (!doc.title.trim() || !doc.body.trim()) return { ok: false, log: 'A post needs a title and some text.' };
  await h.github(env, 'PUT', dest, { message: 'Publish: ' + doc.title, content: h.utf8ToB64(writeDoc(doc)) });
  const [y, m, d] = date.split('-'), live = SITE + '/' + y + '/' + m + '/' + d + '/' + slug + '/';
  let log = 'Committed ' + dest + ' to ' + env.BRANCH + '.';
  try { await h.github(env, 'DELETE', path, { message: 'Publish: remove the draft of ' + doc.title, sha: draft.sha }); log += '\nRemoved the draft.'; }
  catch (e) { log += '\nThe post is published, but the draft could not be removed (' + e.message + '). Delete ' + path + ' by hand.'; }
  return { ok: true, path: null, url: live, log };
}
