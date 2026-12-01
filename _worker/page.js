// The capture page, as one string. Built for a phone: one text box with the keyboard up, one Save button.
// When opened from the Android share sheet it arrives with ?title=&text=&url= and fills itself in.
// (No backticks or dollar-brace inside the page: it lives in a template string.)
export default `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,interactive-widget=resizes-content">
<title>Save</title>
<link rel="manifest" href="/save.webmanifest">
<link rel="icon" href="/images/save-192.png">
<meta name="theme-color" content="#19bb39">
<meta name="robots" content="noindex">
<style>
:root{--bg:#f2f7f3;--panel:#fff;--fg:#17211a;--muted:#5d6b61;--rule:#d5dfd7;--green:#19bb39;--ink:#001804;--mark:#0a7a25;--wash:#e3f1e5}
@media (prefers-color-scheme:dark){:root{--bg:#0a100c;--panel:#141b16;--fg:#e8eee9;--muted:#9fada3;--rule:#2a342d;--green:#19bb39;--ink:#001804;--mark:#5fd97a;--wash:#18261c}}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;display:flex;flex-direction:column;-webkit-text-size-adjust:100%}
main{flex:1;display:flex;flex-direction:column;gap:10px;padding:12px 14px 10px;max-width:640px;width:100%;margin:0 auto;min-height:0}
textarea,input{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--rule);border-radius:12px;padding:12px 14px;width:100%;outline:none}
textarea:focus,input:focus{border-color:var(--mark)}
#note{flex:1;min-height:110px;resize:none}
.link{background:var(--wash);border-radius:12px;padding:10px 12px;display:grid;gap:6px}
.link input{background:transparent;border:0;padding:0;border-radius:0;font-weight:600}
.link .row{display:flex;gap:10px;align-items:center;justify-content:space-between;font-size:14px;color:var(--muted)}
.link .row span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.link button,.small{font:inherit;font-size:14px;border:0;background:none;color:var(--mark);padding:6px 2px}
#quote{border-left:4px solid var(--mark);border-radius:4px 12px 12px 4px;min-height:84px;max-height:32vh;resize:none;font-size:16px}
.tags{display:flex;gap:8px;align-items:center;overflow-x:auto;scrollbar-width:none}
.tags input{flex:0 0 132px;padding:8px 12px;font-size:15px}
.tags button{flex:none;font:inherit;font-size:14px;border:1px solid var(--rule);background:var(--panel);color:var(--fg);border-radius:99px;padding:7px 12px}
.tags button[aria-pressed="true"]{background:var(--mark);border-color:var(--mark);color:var(--bg)}
footer{padding:0 14px calc(12px + env(safe-area-inset-bottom));max-width:640px;width:100%;margin:0 auto;display:grid;gap:8px}
#save{font:inherit;font-weight:700;font-size:18px;border:0;border-radius:14px;background:var(--green);color:var(--ink);padding:16px;width:100%}
#save:disabled{opacity:.5}
#msg{font-size:14px;color:var(--muted);text-align:center;min-height:20px;margin:0}
#done{position:fixed;inset:0;background:var(--green);color:var(--ink);display:grid;place-content:center;text-align:center;gap:10px;padding:24px}
#done b{font-size:44px;line-height:1}
#done p{margin:0;font-size:17px;max-width:30ch}
#done button{font:inherit;font-weight:700;margin-top:14px;border:2px solid var(--ink);background:none;color:var(--ink);border-radius:12px;padding:12px 18px}
[hidden]{display:none!important}
</style>
</head>
<body>
<main>
  <div class="link" id="linkbox" hidden>
    <input id="title" placeholder="Title (looked up when you save)" aria-label="Title" autocomplete="off">
    <div class="row"><span id="host"></span><button type="button" id="unlink">Remove link</button></div>
  </div>
  <textarea id="quote" aria-label="Quote" placeholder="Quote" hidden></textarea>
  <textarea id="note" aria-label="Note" placeholder="Note, idea, or a link" autofocus></textarea>
  <div class="tags" id="tags"><input id="tag" placeholder="tags" aria-label="Tags, separated by commas" autocomplete="off" autocapitalize="none"></div>
</main>
<footer>
  <p id="msg" aria-live="polite"></p>
  <button type="button" id="save">Save</button>
</footer>
<div id="done" hidden><b>Saved</b><p id="donetitle"></p><button type="button" id="again">Save another</button></div>
<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var url = '', shared = false, picked = {};
  function get(k, d) { try { return JSON.parse(localStorage.getItem(k)) || d; } catch (e) { return d; } }
  function put(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  function today() { var d = new Date(); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); }
  function host(u) { try { return new URL(u).hostname.replace(/^www\\./, ''); } catch (e) { return u; } }

  function setLink(u, title) {
    url = u ? u.replace(/#:~:text=.*$/, '') : '';
    $('linkbox').hidden = !url; $('host').textContent = host(url); $('title').value = title || '';
    $('note').placeholder = url ? 'Your note (optional)' : 'Note, idea, or a link';
  }
  function highlight(u) {
    var m = /#:~:text=([^&]*)/.exec(u); if (!m) return '';
    var parts = m[1].split(',').filter(function (p) { return p && !/-$/.test(p) && !/^-/.test(p); });
    if (parts.length !== 1) return '';
    try { return decodeURIComponent(parts[0]).trim(); } catch (e) { return ''; }
  }
  function setQuote(text) { $('quote').value = text || ''; $('quote').hidden = !text; }

  // What the share sheet sent. Apps differ: the link is often inside "text", and Chrome sends selected words in quotes.
  function fromShare() {
    var p = new URLSearchParams(location.search), title = (p.get('title') || '').trim(), text = (p.get('text') || '').trim(), u = (p.get('url') || '').trim();
    if (!title && !text && !u) return;
    shared = true;
    var m = /https?:\\/\\/\\S+/.exec(text);
    if (!u && m) { u = m[0]; text = text.replace(m[0], '').trim(); }
    else if (u) text = text.replace(u, '').trim();
    var quoted = /^["\\u201c][\\s\\S]*["\\u201d]$/.test(text);
    if (quoted) text = text.slice(1, -1).trim();
    // Chrome titles a shared selection "Including link: https://site/", which is not the page's title.
    // Leave the title empty then, and the title is looked up from the page when it is saved.
    if (/^including link:/i.test(title) || /https?:\\/\\//.test(title)) title = '';
    if (!u) { $('note').value = [title, text].filter(Boolean).join('\\n\\n'); }
    else {
      if (!text) text = highlight(u); // a "link to highlight" carries the words when the selection was short
      if (text && !quoted && !title) { title = text; text = ''; }
      if (text === title) text = '';
      setLink(u, title); setQuote(text);
    }
    history.replaceState(null, '', location.pathname);
  }

  function tags() {
    var typed = $('tag').value.split(',').map(function (t) { return t.trim().toLowerCase(); }).filter(Boolean);
    Object.keys(picked).forEach(function (t) { if (picked[t] && typed.indexOf(t) < 0) typed.push(t); });
    return typed;
  }
  function drawTags() {
    [].slice.call($('tags').querySelectorAll('button')).forEach(function (b) { b.remove(); });
    get('save:tags', []).slice(0, 8).forEach(function (t) {
      var b = document.createElement('button'); b.type = 'button'; b.textContent = t; b.setAttribute('aria-pressed', !!picked[t]);
      b.addEventListener('click', function () { picked[t] = !picked[t]; b.setAttribute('aria-pressed', picked[t]); });
      $('tags').appendChild(b);
    });
  }
  function remember(used) {
    var all = get('save:tags', []);
    used.forEach(function (t) { all = all.filter(function (x) { return x !== t; }); all.unshift(t); });
    put('save:tags', all.slice(0, 20));
  }

  function current() {
    var note = $('note').value.trim(), u = url, title = $('title').value.trim();
    if (!u) { var only = /^https?:\\/\\/\\S+$/.exec(note); if (only) { u = note; note = ''; } } // a bare link typed as a note is a link
    return { url: u, title: u ? title : '', quote: $('quote').hidden ? '' : $('quote').value.trim(), note: note, tags: tags(), date: today() };
  }
  function send(item) {
    return fetch('/save/api/save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(item) }).then(function (r) {
      return r.json().then(function (j) { if (!r.ok) { var e = new Error(j.error || 'not saved'); e.final = r.status >= 400 && r.status < 500 && r.status !== 403; throw e; } return j; });
    });
  }
  // Anything that could not be sent (no signal, signed out) waits on this phone and goes the next time the page is open.
  function flush() {
    var waiting = get('save:queue', []);
    if (!waiting.length) return Promise.resolve();
    return send(waiting[0]).then(function () { put('save:queue', get('save:queue', []).slice(1)); return flush(); }, function (e) {
      if (e.final) { put('save:queue', get('save:queue', []).slice(1)); return flush(); }
    }).then(waitingNote);
  }
  function waitingNote() {
    var n = get('save:queue', []).length;
    if (n) $('msg').textContent = n + (n === 1 ? ' item is' : ' items are') + ' waiting on this phone and will send when the page can reach the site. If this stays, reload to sign in again.';
  }
  function reset() { setLink('', ''); setQuote(''); $('note').value = ''; $('tag').value = ''; picked = {}; drawTags(); $('done').hidden = true; $('save').disabled = false; $('msg').textContent = ''; waitingNote(); $('note').focus(); }
  function finished(title, queued) {
    $('donetitle').textContent = queued ? 'Kept on this phone. It will send when you are back online.' : title;
    $('done').querySelector('b').textContent = queued ? 'Waiting' : 'Saved';
    $('done').hidden = false;
    if (shared && !queued) setTimeout(function () { window.close(); }, 900); // back to the app you shared from, where the browser allows it
  }
  function save() {
    var item = current();
    if (!item.url && !item.note && !item.quote) { $('msg').textContent = 'Nothing to save yet.'; return; }
    $('save').disabled = true; $('msg').textContent = 'Saving…';
    remember(item.tags);
    send(item).then(function (r) { finished(r.title, false); }, function (e) {
      if (e.final) { $('save').disabled = false; $('msg').textContent = 'Not saved: ' + e.message; return; }
      put('save:queue', get('save:queue', []).concat([item])); finished('', true);
    });
  }

  $('save').addEventListener('click', save);
  $('again').addEventListener('click', function () { shared = false; reset(); });
  $('unlink').addEventListener('click', function () { var t = $('title').value; setLink('', ''); if (t && !$('note').value) $('note').value = t; });
  document.addEventListener('keydown', function (e) { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') save(); });
  window.addEventListener('online', flush);
  drawTags(); fromShare(); flush(); waitingNote();
  if (!shared) $('note').focus();
})();
</script>
</body>
</html>`;
