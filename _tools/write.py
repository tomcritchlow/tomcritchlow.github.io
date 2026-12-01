#!/usr/bin/env python3
"""A local writing app for tomcritchlow.com.

    python3 _tools/write.py          the app, at http://127.0.0.1:4321
    python3 _tools/write.py --mcp    the same drafts and library as an MCP server, for agents

Drafts are plain Markdown files in wiki/drafts/, edited in place. Saved links and quotes are
Markdown files in _library/. "Publish" moves a draft into _posts/, commits just that post and
its images, and pushes to master; "Put on site" does the same for new library files.

Nothing here is needed to publish: a post is still only a Markdown file in _posts/.
The server listens on this machine only and every request needs a token issued to the page.
The file work lives in _tools/write/core.py.
"""
import datetime, http.server, json, mimetypes, os, secrets, subprocess, sys, threading, webbrowser
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'write'))
import core
from core import ROOT, DRAFTS, POSTS, IMAGES

PORT = int(os.environ.get('WRITE_PORT', '4321'))
TOKEN = secrets.token_urlsafe(18)
ENV = dict(os.environ, PATH='/opt/homebrew/bin:' + os.environ.get('PATH', ''))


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
        q = lambda name: parse_qs(url.query).get(name, [''])[0]
        if url.path == '/':
            page = open(os.path.join(ROOT, '_tools/write/app.html'), encoding='utf-8').read().replace('__CONFIG__', json.dumps({'base': '', 'token': TOKEN, 'hosted': False}))
            return self.send(200, page, 'text/html')
        if url.path.startswith('/api/'):
            if self.headers.get('X-Token') != TOKEN:
                return self.send(403, {'error': 'forbidden'})
            try:
                if url.path == '/api/list':
                    return self.send(200, {'drafts': core.listing(DRAFTS), 'posts': core.listing(POSTS, 12), 'branch': core.branch()})
                if url.path == '/api/doc':
                    full = core.safe(q('path'))
                    title, subtitle, _, body = core.read_doc(full)
                    return self.send(200, {'title': title, 'subtitle': subtitle, 'body': body, 'rev': os.path.getmtime(full)})
                if url.path == '/api/stat':
                    return self.send(200, {'rev': os.path.getmtime(core.safe(q('path')))})
                if url.path == '/api/library':
                    if q('fresh') == '1':
                        core.pull()
                    found = core.search_library(q('q'), 40, q('quotes') == '1')
                    found['pending'] = len(core.library_pending())
                    return self.send(200, found)
                if url.path == '/api/details':
                    return self.send(200, core.page_details(q('url')))
            except (ValueError, OSError) as e:
                return self.send(400, {'error': str(e)})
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
                stem = core.slugify(stem) if stem and stem != 'image' else datetime.datetime.now().strftime('%Y-%m-%d-%H-%M-%S')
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
                full = core.safe(data['path'])
                if not data.get('force') and data.get('rev') and abs(os.path.getmtime(full) - data['rev']) > 0.001:
                    return self.send(409, {'error': 'changed on disk'})
                return self.send(200, {'ok': True, 'rev': core.save_doc(data['path'], data.get('title', ''), data.get('subtitle', ''), data.get('body', ''))})
            if url.path == '/api/new':
                return self.send(200, {'path': core.new_draft(data.get('title'))})
            if url.path == '/api/publish':
                return self.send(200, core.publish(data['path'], data.get('slug', ''), data.get('date', '')))
            if url.path == '/api/library/save':
                return self.send(200, core.save_to_library(data.get('url'), data.get('title'), data.get('author'),
                                                           data.get('quote'), data.get('note'), data.get('tags')))
            if url.path == '/api/library/sync':
                return self.send(200, core.sync_library())
        except (ValueError, KeyError, OSError) as e:
            return self.send(400, {'error': str(e)})
        self.send(404, {'error': 'unknown'})


if __name__ == '__main__':
    if '--mcp' in sys.argv:
        import mcp
        mcp.serve()
        sys.exit(0)
    address = 'http://127.0.0.1:%d/' % PORT
    try:
        server = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    except OSError:
        print('Port %d is in use, so the writing app is probably already running. Opening %s' % (PORT, address))
        if '--no-open' not in sys.argv:
            webbrowser.open(address)
        sys.exit(0)
    print('Writing app running at ' + address + '  (Ctrl-C to stop)')
    threading.Thread(target=core.pull, daemon=True).start()  # pick up anything saved from the phone
    if '--no-open' not in sys.argv:
        threading.Timer(0.4, lambda: webbrowser.open(address)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopped.')
