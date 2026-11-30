#!/usr/bin/env python3
"""A local writing app for tomcritchlow.com.

    python3 _tools/write.py        (from the repo root; opens http://127.0.0.1:4321)

Drafts are plain Markdown files in wiki/drafts/. The app edits them in place, shows a
preview in the real post design, saves pasted images into images/, and "Publish" moves
the draft into _posts/, commits just that post and its images, and pushes to master.

Nothing here is needed to publish: a post is still only a Markdown file in _posts/.
The server listens on this machine only and every request needs a token issued to the page.
"""
import datetime, http.server, json, mimetypes, os, re, secrets, subprocess, sys, threading, webbrowser
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRAFTS, POSTS, IMAGES = 'wiki/drafts', '_posts', 'images'
PORT = int(os.environ.get('WRITE_PORT', '4321'))
TOKEN = secrets.token_urlsafe(18)
ENV = dict(os.environ, PATH='/opt/homebrew/bin:' + os.environ.get('PATH', ''))
FM = re.compile(r'\A---\n(.*?)\n---\n?', re.S)


def git(*args):
    p = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr).strip()


def safe(path):
    """Resolve a repo-relative path and insist it is a Markdown file in drafts or posts."""
    full = os.path.realpath(os.path.join(ROOT, path))
    for folder in (DRAFTS, POSTS):
        base = os.path.realpath(os.path.join(ROOT, folder))
        if os.path.dirname(full) == base and full.endswith('.md'):
            return full
    raise ValueError('not an editable file: ' + path)


def unquote_yaml(v):
    v = v.strip()
    if len(v) > 1 and v[0] == v[-1] == '"':
        try:
            return json.loads(v)
        except ValueError:
            return v[1:-1]
    if len(v) > 1 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return v


def quote_yaml(v):
    plain = re.fullmatch(r"[A-Za-z0-9][^:#\n\"']*", v) and not v.endswith(' ')
    return v if plain else json.dumps(v, ensure_ascii=False)


def read_doc(full):
    text = open(full, encoding='utf-8').read().replace('\r\n', '\n')
    m = FM.match(text)
    head, body = (m.group(1), text[m.end():]) if m else ('', text)
    meta, extra = {}, []
    for line in head.split('\n'):
        k = re.match(r'(title|subtitle):\s*(.*)$', line)
        if k:
            meta[k.group(1)] = unquote_yaml(k.group(2))
        elif line.strip():
            extra.append(line)
    return meta.get('title', ''), meta.get('subtitle', ''), extra, body.lstrip('\n')


def write_doc(full, title, subtitle, extra, body):
    head = ['title: ' + quote_yaml(title)]
    if subtitle:
        head.append('subtitle: ' + quote_yaml(subtitle))
    if not any(l.startswith('layout:') for l in extra):
        extra = extra + ['layout: blog']
    text = '---\n' + '\n'.join(head + extra) + '\n---\n\n' + body.rstrip('\n') + '\n'
    tmp = full + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, full)


def slugify(s):
    return re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-')[:70] or 'untitled'


def listing(folder, limit=None):
    out = []
    base = os.path.join(ROOT, folder)
    for name in os.listdir(base):
        if not name.endswith('.md'):
            continue
        full = os.path.join(base, name)
        try:
            title, subtitle, _, body = read_doc(full)
        except (OSError, UnicodeDecodeError):
            continue
        out.append({'path': folder + '/' + name, 'title': title or name, 'subtitle': subtitle,
                    'words': len(body.split()), 'mtime': os.path.getmtime(full)})
    out.sort(key=lambda d: d['mtime' if folder == DRAFTS else 'path'], reverse=True)
    return out[:limit] if limit else out


class Renderer:
    """One long-lived Ruby process running the same Markdown engine the site is built with."""
    def __init__(self):
        self.proc, self.lock = None, threading.Lock()

    def render(self, md):
        with self.lock:
            try:
                if self.proc is None or self.proc.poll() is not None:
                    self.proc = subprocess.Popen(
                        ['mise', 'exec', '--', 'ruby', os.path.join(ROOT, '_tools/write/render.rb')],
                        cwd=ROOT, env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                self.proc.stdin.write(json.dumps({'md': md}) + '\n')
                self.proc.stdin.flush()
                return json.loads(self.proc.stdout.readline())['html']
            except Exception as e:  # preview is a convenience; never take the editor down with it
                self.proc = None
                return '<p><em>Preview is unavailable (%s). Your text is still being saved.</em></p>' % type(e).__name__


RENDER = Renderer()


def publish(path, slug, date):
    src = safe(path)
    if os.path.dirname(src) != os.path.realpath(os.path.join(ROOT, DRAFTS)):
        return {'ok': False, 'log': 'Only drafts can be published.'}
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date) or not re.fullmatch(r'[a-z0-9]+(-[a-z0-9]+)*', slug):
        return {'ok': False, 'log': 'The date must look like 2026-01-31 and the address may only use a-z, 0-9 and hyphens.'}
    code, branch = git('rev-parse', '--abbrev-ref', 'HEAD')
    if branch != 'master':
        return {'ok': False, 'log': 'The repo is on branch "%s". Switch to master before publishing.' % branch}
    dest_rel = '%s/%s-%s.md' % (POSTS, date, slug)
    dest = os.path.join(ROOT, dest_rel)
    if os.path.exists(dest):
        return {'ok': False, 'log': dest_rel + ' already exists.'}
    title, subtitle, extra, body = read_doc(src)
    if not title.strip() or not body.strip():
        return {'ok': False, 'log': 'A post needs a title and some text.'}
    log, paths = [], [dest_rel]
    tracked = git('ls-files', '--error-unmatch', path)[0] == 0
    if tracked:
        code, out = git('mv', path, dest_rel)
        if code:
            return {'ok': False, 'log': out}
        paths.append(path)
    else:
        os.replace(src, dest)
    write_doc(dest, title, subtitle, extra, body)
    for img in sorted(set(re.findall(r'/(images/[^\s)"\'>]+)', body))):
        if os.path.isfile(os.path.join(ROOT, img)) and git('status', '--porcelain', '--', img)[1]:
            paths.append(img)
    present = [p for p in paths if os.path.exists(os.path.join(ROOT, p))]  # a moved draft's old path is gone
    for step in (('add', '--', *present), ('commit', '-m', 'Publish: ' + title, '--', *paths), ('push', 'origin', 'master')):
        code, out = git(*step)
        log.append('$ git ' + ' '.join(step[:2]) + '\n' + out)
        if code:
            return {'ok': False, 'path': dest_rel, 'log': '\n\n'.join(log) +
                    '\n\nThe post is now at ' + dest_rel + ' but this step failed, so it is not live yet.'}
    y, m, d = date.split('-')
    return {'ok': True, 'path': dest_rel, 'url': 'https://tomcritchlow.com/%s/%s/%s/%s/' % (y, m, d, slug), 'log': '\n\n'.join(log)}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype='application/json'):
        data = body if isinstance(body, bytes) else (json.dumps(body) if ctype == 'application/json' else body).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith('text/') or ctype == 'application/json' else ''))
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        return self.headers.get('Host', '') in ('127.0.0.1:%d' % PORT, 'localhost:%d' % PORT)

    def do_GET(self):
        if not self.local():
            return self.send(403, {'error': 'forbidden'})
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == '/':
            page = open(os.path.join(ROOT, '_tools/write/app.html'), encoding='utf-8').read().replace('__TOKEN__', TOKEN)
            return self.send(200, page, 'text/html')
        if url.path.startswith('/api/'):
            if self.headers.get('X-Token') != TOKEN:
                return self.send(403, {'error': 'forbidden'})
            if url.path == '/api/list':
                return self.send(200, {'drafts': listing(DRAFTS), 'posts': listing(POSTS, 12), 'branch': git('rev-parse', '--abbrev-ref', 'HEAD')[1]})
            if url.path == '/api/doc':
                try:
                    full = safe(q.get('path', [''])[0])
                    title, subtitle, extra, body = read_doc(full)
                except (ValueError, OSError) as e:
                    return self.send(400, {'error': str(e)})
                return self.send(200, {'title': title, 'subtitle': subtitle, 'body': body, 'mtime': os.path.getmtime(full)})
            return self.send(404, {'error': 'unknown'})
        # static files for the preview: the working copy first, then the last local build
        rel = os.path.normpath(url.path.lstrip('/'))
        if rel.startswith('..') or rel.startswith('.git'):
            return self.send(403, 'forbidden', 'text/plain')
        for base in (ROOT, os.path.join(ROOT, '_site')):
            full = os.path.join(base, rel)
            if os.path.isfile(full) and rel.split(os.sep)[0] in ('css', 'js', 'fonts', 'images', 'posts.json'):
                if base == ROOT and rel == 'posts.json':
                    continue  # the working copy is a template; only the built one is JSON
                return self.send(200, open(full, 'rb').read(), mimetypes.guess_type(full)[0] or 'application/octet-stream')
        self.send(404, 'not found', 'text/plain')

    def do_POST(self):
        if not self.local() or self.headers.get('X-Token') != TOKEN:
            return self.send(403, {'error': 'forbidden'})
        url = urlparse(self.path)
        length = int(self.headers.get('Content-Length', '0'))
        if length > 25 * 1024 * 1024:
            return self.send(413, {'error': 'too large'})
        raw = self.rfile.read(length)
        try:
            if url.path == '/api/image':
                name = parse_qs(url.query).get('name', ['image.png'])[0]
                stem, ext = os.path.splitext(os.path.basename(name))
                if ext.lower() not in ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg'):
                    return self.send(400, {'error': 'not an image'})
                stem = slugify(stem) if stem and stem != 'image' else datetime.datetime.now().strftime('%Y-%m-%d-%H-%M-%S')
                rel, n = '%s/%s%s' % (IMAGES, stem, ext.lower()), 1
                while os.path.exists(os.path.join(ROOT, rel)):
                    n += 1
                    rel = '%s/%s-%d%s' % (IMAGES, stem, n, ext.lower())
                with open(os.path.join(ROOT, rel), 'wb') as f:
                    f.write(raw)
                return self.send(200, {'path': '/' + rel})
            data = json.loads(raw or b'{}')
            if url.path == '/api/render':
                return self.send(200, {'html': RENDER.render(data.get('md', ''))})
            if url.path == '/api/save':
                full = safe(data['path'])
                if data.get('mtime') and os.path.getmtime(full) > data['mtime'] + 0.001:
                    return self.send(409, {'error': 'This file changed on disk since you opened it. Reload it before saving.'})
                _, _, extra, _ = read_doc(full)
                write_doc(full, data.get('title', ''), data.get('subtitle', ''), extra, data.get('body', ''))
                return self.send(200, {'ok': True, 'mtime': os.path.getmtime(full)})
            if url.path == '/api/new':
                title = (data.get('title') or 'Untitled').strip()
                stem = datetime.date.today().isoformat() + '-' + slugify(title)
                rel, n = '%s/%s.md' % (DRAFTS, stem), 1
                while os.path.exists(os.path.join(ROOT, rel)):
                    n += 1
                    rel = '%s/%s-%d.md' % (DRAFTS, stem, n)
                write_doc(os.path.join(ROOT, rel), title, '', ['layout: blog'], '')
                return self.send(200, {'path': rel})
            if url.path == '/api/publish':
                return self.send(200, publish(data['path'], data.get('slug', ''), data.get('date', '')))
        except (ValueError, KeyError, OSError) as e:
            return self.send(400, {'error': str(e)})
        self.send(404, {'error': 'unknown'})


if __name__ == '__main__':
    server = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    address = 'http://127.0.0.1:%d/' % PORT
    print('Writing app running at ' + address + '  (Ctrl-C to stop)')
    if '--no-open' not in sys.argv:
        threading.Timer(0.4, lambda: webbrowser.open(address)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopped.')
