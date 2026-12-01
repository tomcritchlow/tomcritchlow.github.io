"""Everything the writing app and its MCP server do to files: drafts, the library, publishing.

All of it is plain file work in this repo. Drafts are Markdown files in wiki/drafts/, saved
links and quotes are Markdown files in _library/, and nothing reaches the site until a
commit is pushed (publish() for a post, sync_library() for saved links).
"""
import datetime, html, json, os, re, subprocess, sys, urllib.request
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DRAFTS, POSTS, IMAGES, LIBRARY, CITED = 'wiki/drafts', '_posts', 'images', '_library', '_data/cited.yml'
FM = re.compile(r'\A---\n(.*?)\n---\n?', re.S)


def git(*args):
    p = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr).strip()


# Saves from the phone are committed straight to GitHub, so this machine can be behind. Anything
# not yet committed here is set aside and put back around the pull.
PULL = ('pull', '--rebase', '--autostash', 'origin', 'master')


def pull():
    """Bring in what was saved elsewhere. Quietly does nothing off master or offline."""
    if branch() != 'master':
        return False
    code, out = git(*PULL)
    if code:
        git('rebase', '--abort')
    return code == 0


def branch():
    return git('rev-parse', '--abbrev-ref', 'HEAD')[1]


def today():
    return datetime.date.today().isoformat()


def write_text(full, text):
    tmp = full + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, full)  # a crash mid-write leaves the old file, never half of the new one


def read_text(full):
    with open(full, encoding='utf-8') as f:
        return f.read().replace('\r\n', '\n')


# ------------------------------------------------------------------ drafts and posts

def safe(path, drafts_only=False):
    """Resolve a repo-relative path and insist it is a Markdown file in drafts (or posts)."""
    if '/' not in path:
        path = DRAFTS + '/' + path
    full = os.path.realpath(os.path.join(ROOT, path))
    for folder in ((DRAFTS,) if drafts_only else (DRAFTS, POSTS)):
        base = os.path.realpath(os.path.join(ROOT, folder))
        if os.path.dirname(full) == base and full.endswith('.md'):
            return full
    raise ValueError('not an editable %s: %s' % ('draft' if drafts_only else 'file', path))


def rel(full):
    return os.path.relpath(full, ROOT)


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
    text = read_text(full)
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
    write_text(full, '---\n' + '\n'.join(head + extra) + '\n---\n\n' + body.rstrip('\n') + '\n')


def slugify(s, sep='-', limit=70):
    return re.sub(r'[^a-z0-9]+', sep, s.lower()).strip(sep)[:limit].strip(sep) or 'untitled'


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


def new_draft(title, subtitle='', body=''):
    title = (title or 'Untitled').strip()
    stem = today() + '-' + slugify(title)
    path, n = '%s/%s.md' % (DRAFTS, stem), 1
    while os.path.exists(os.path.join(ROOT, path)):
        n += 1
        path = '%s/%s-%d.md' % (DRAFTS, stem, n)
    write_doc(os.path.join(ROOT, path), title, subtitle, ['layout: blog'], body)
    return path


def save_doc(path, title=None, subtitle=None, body=None, drafts_only=False):
    """Replace the given parts of a file; parts left as None keep what is on disk."""
    full = safe(path, drafts_only)
    old_title, old_subtitle, extra, old_body = read_doc(full)
    write_doc(full, old_title if title is None else title, old_subtitle if subtitle is None else subtitle,
              extra, old_body if body is None else body)
    return os.path.getmtime(full)


def refresh_cited():
    """Re-run the library extraction so _data/cited.yml matches the posts. Best effort."""
    try:
        subprocess.run([sys.executable, os.path.join(ROOT, '_tools/extract-library.py')], cwd=ROOT,
                       capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        pass
    return bool(git('status', '--porcelain', '--', CITED)[1])


def publish(path, slug, date):
    src = safe(path, drafts_only=True)
    path = rel(src)
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date) or not re.fullmatch(r'[a-z0-9]+(-[a-z0-9]+)*', slug):
        return {'ok': False, 'log': 'The date must look like 2026-01-31 and the address may only use a-z, 0-9 and hyphens.'}
    if branch() != 'master':
        return {'ok': False, 'log': 'The repo is on branch "%s". Switch to master before publishing.' % branch()}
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
    if refresh_cited():  # the new post's links and quotes join the library in the same commit
        paths.append(CITED)
    present = [p for p in paths if os.path.exists(os.path.join(ROOT, p))]  # a moved draft's old path is gone
    for step in (('add', '--', *present), ('commit', '-m', 'Publish: ' + title, '--', *paths), PULL, ('push', 'origin', 'master')):
        code, out = git(*step)
        log.append('$ git ' + ' '.join(step[:2]) + '\n' + out)
        if code:
            if step is PULL:
                git('rebase', '--abort')
            return {'ok': False, 'path': dest_rel, 'log': '\n\n'.join(log) +
                    '\n\nThe post is now at ' + dest_rel + ' but this step failed, so it is not live yet.'}
    y, m, d = date.split('-')
    return {'ok': True, 'path': dest_rel, 'url': 'https://tomcritchlow.com/%s/%s/%s/%s/' % (y, m, d, slug), 'log': '\n\n'.join(log)}


# ------------------------------------------------------------------------- library

def front_matter(text):
    """A forgiving reader for the hand-written front matter in _library/: scalars and simple lists."""
    m = FM.match(text)
    if not m:
        return {}, text
    data, key = {}, None
    for line in m.group(1).split('\n'):
        k = re.match(r'([A-Za-z_]+):\s*(.*)$', line)
        if k:
            key, v = k.group(1), k.group(2).strip()
            if v.startswith('['):
                data[key] = [unquote_yaml(x) for x in v.strip('[]').split(',') if x.strip()]
            else:
                data[key] = unquote_yaml(v) if v else []
        elif key and line.strip().startswith('- ') and isinstance(data.get(key), list):
            data[key].append(unquote_yaml(line.strip()[2:]))
    return data, text[m.end():]


def text_of(v):
    return v.strip() if isinstance(v, str) else ''


def domain_of(url):
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith('www.') else host


def same_link(url):
    """A key for "is this the same page": scheme, www, trailing slash and #fragment do not count."""
    u = urlparse(url.strip())
    return domain_of(url) + u.path.rstrip('/') + ('?' + u.query if u.query else '')


def cited_value(v):
    v = v.strip()
    if v.startswith('"'):
        return unquote_yaml(v)
    return True if v == 'true' else v


def load_cited():
    """Read _data/cited.yml. The file is machine-written (see _tools/extract-library.py), so its shape is fixed."""
    entries, cur, sub, mode = [], None, None, None
    try:
        lines = read_text(os.path.join(ROOT, CITED)).split('\n')
    except OSError:
        return entries
    for line in lines:
        if line.startswith('- id: '):
            cur = {'id': cited_value(line[6:]), 'quotes': [], 'cited_in': []}
            entries.append(cur)
        elif cur is None or not line.strip() or line.startswith('#'):
            continue
        elif line.startswith('    - '):
            k, _, v = line[6:].partition(':')
            sub = {k: cited_value(v)}
            cur[mode].append(sub)
        elif line.startswith('      '):
            k, _, v = line.strip().partition(':')
            sub[k] = cited_value(v)
        else:
            k, _, v = line.strip().partition(':')
            if k in ('quotes', 'cited_in'):
                mode = k
            else:
                cur[k] = cited_value(v)
    return entries


QUOTEBACK = re.compile(r'<blockquote class="quoteback"[^>]*>(.*?)</blockquote>', re.S)


def body_quote(inner):
    inner = re.sub(r'<footer.*?</footer>', '', inner, flags=re.S)
    inner = re.sub(r'</p>|</h\d>|</li>|<br\s*/?>', '\n\n', inner)
    paras = [re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', p))).strip() for p in inner.split('\n\n')]
    return '\n\n'.join(p for p in paras if p)


_cache = {'sig': None, 'items': []}


def library():
    """Every saved and cited source as one list, newest first. Rebuilt when the files change."""
    base = os.path.join(ROOT, LIBRARY)
    names = sorted(n for n in os.listdir(base) if n.endswith('.md'))
    cited_path = os.path.join(ROOT, CITED)
    sig = (len(names), sum(os.path.getmtime(os.path.join(base, n)) for n in names),
           os.path.getmtime(cited_path) if os.path.exists(cited_path) else 0)
    if sig == _cache['sig']:
        return _cache['items']
    items, by_slug = [], {}
    for name in names:
        try:
            fm, body = front_matter(read_text(os.path.join(base, name)))
        except (OSError, UnicodeDecodeError):
            continue
        link, tags = text_of(fm.get('link')), fm.get('tags') if isinstance(fm.get('tags'), list) else []
        if 'microblog' in tags or 'micro.blog' in link:
            continue
        slug = name[:-3]
        quotes = fm.get('insights') if isinstance(fm.get('insights'), list) else []
        quotes = quotes + [body_quote(m.group(1)) for m in QUOTEBACK.finditer(body)]  # older saves keep the quote in the body
        body = re.sub(r'<script[^>]*quoteback[^>]*></script>', '', QUOTEBACK.sub('', body))
        item = {'id': 'saved:' + slug, 'saved': slug, 'path': LIBRARY + '/' + name, 'url': link, 'domain': domain_of(link),
                'title': text_of(fm.get('title')) or slug, 'author': text_of(fm.get('author')), 'kind': 'saved',
                'date': str(fm.get('date_saved') or '')[:10], 'quotes': [q for q in quotes if text_of(q)],
                'note': body.strip(), 'tags': [t for t in tags if text_of(t)], 'cited': [], 'hidden': False}
        items.append(item)
        by_slug[slug] = item
    for e in load_cited():
        quotes = [q.get('text', '') for q in e['quotes'] if q.get('text')]
        cited = [{'url': c.get('url', ''), 'title': c.get('title', '')} for c in e['cited_in']]
        mine = by_slug.get(e.get('saved') or '')
        if mine:
            mine['cited'] = cited
            mine['quotes'] += [q for q in quotes if q not in mine['quotes']]
            continue
        url = e.get('url', '')
        items.append({'id': e['id'], 'saved': '', 'path': '', 'url': url, 'domain': e.get('domain', ''),
                      'title': e.get('title') or '', 'author': e.get('author_name') or e.get('author') or '',
                      'kind': e.get('kind', 'link'), 'date': e.get('last_cited', ''), 'quotes': quotes, 'note': '',
                      'tags': [], 'cited': cited, 'hidden': bool(e.get('short') or e.get('profile') or e.get('indirect'))})
    for it in items:
        it['hay'] = ' '.join([it['title'], it['author'], it['domain'], it['url'], it['note'], ' '.join(it['quotes']),
                              ' '.join(c['title'] for c in it['cited'])] + ['tag:' + t for t in it['tags']]).lower()
    items.sort(key=lambda it: it['date'], reverse=True)
    _cache.update(sig=sig, items=items)
    return items


def quoteback(item, quote):
    """The Quoteback markup the site turns into a quote card."""
    e = html.escape
    paras = [p.strip() for p in re.split(r'\n\s*\n', quote.strip()) if p.strip()]
    url, author = item.get('url', ''), item.get('author', '')
    foot = e(author, quote=False)
    if url:
        foot += '%s<cite><a href="%s">%s</a></cite>' % (' ' if foot else '', e(url), e(url, quote=False))
    return ('<blockquote class="quoteback" data-title="%s" data-author="%s"%s>\n%s\n<footer>%s</footer>\n</blockquote>'
            % (e(item.get('title', '')), e(author), ' cite="%s"' % e(url) if url else '',
               '\n'.join('<p>%s</p>' % e(p, quote=False) for p in paras), foot))


def public(item, snippets=True):
    """An item as the app and agents see it."""
    title = item['title'] or (item['domain'] + urlparse(item['url']).path if item['url'] else 'Untitled')
    out = {k: item[k] for k in ('id', 'url', 'domain', 'author', 'kind', 'date', 'tags', 'path')}
    out.update(title=title, saved=bool(item['saved']), note=item['note'][:600], cited_in=item['cited'],
               link_markdown='[%s](%s)' % (title.replace('[', '(').replace(']', ')'), item['url']) if item['url'] else title,
               quotes=[{'text': q, 'quoteback': quoteback(dict(item, title=title), q)} if snippets else {'text': q}
                       for q in item['quotes']])
    return out


def search_library(query='', limit=40, quotes_only=False, snippets=True):
    words = query.lower().split()
    found = [it for it in library() if all(w in it['hay'] for w in words)
             and (it['quotes'] or not quotes_only) and (words or not it['hidden'])]
    return {'total': len(found), 'items': [public(it, snippets) for it in found[:limit]]}


def page_details(url):
    """Fetch a page's title and author so a saved link does not have to be typed out. Best effort."""
    if urlparse(url).scheme not in ('http', 'https'):
        return {'title': '', 'author': ''}
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; link-saver)', 'Accept': 'text/html'})
        with urllib.request.urlopen(req, timeout=6) as r:
            raw = r.read(400000)
            page = raw.decode(r.headers.get_content_charset() or 'utf-8', 'replace')
    except Exception:
        return {'title': '', 'author': ''}

    def meta(*names):
        for n in names:
            for pat in (r'<meta[^>]+(?:property|name)=["\']%s["\'][^>]*content=["\']([^"\']*)' % re.escape(n),
                        r'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']%s["\']' % re.escape(n)):
                m = re.search(pat, page, re.I)
                if m and m.group(1).strip():
                    return html.unescape(m.group(1)).strip()
        return ''
    t = re.search(r'<title[^>]*>(.*?)</title>', page, re.I | re.S)
    title = meta('og:title', 'twitter:title') or (html.unescape(re.sub(r'\s+', ' ', t.group(1))).strip() if t else '')
    return {'title': title[:200], 'author': meta('author', 'article:author', 'og:site_name')[:120]}


def add_insight(full, quote):
    """Add one quote to an existing library file's `insights:` list, leaving the rest of the file as written."""
    text = read_text(full)
    m = FM.match(text)
    item = ' - ' + json.dumps(quote, ensure_ascii=False)
    if not m:
        return write_text(full, '---\ninsights:\n%s\n---\n\n%s' % (item, text))
    lines = m.group(1).split('\n')
    at = next((i for i, l in enumerate(lines) if re.match(r'insights:\s*(\[\s*\])?\s*$', l)), None)
    if at is None:
        lines += ['insights:', item]
    else:
        lines[at] = 'insights:'
        end = at + 1
        while end < len(lines) and re.match(r'\s*- ', lines[end]):
            end += 1
        lines.insert(end, item)
    write_text(full, '---\n' + '\n'.join(lines) + '\n---\n' + text[m.end():])


def save_to_library(url='', title='', author='', quote='', note='', tags=None):
    """Save a link, a quote, or both, as a file in _library/. A page saved before gets the quote added to its file."""
    url, title, author, quote, note = [(v or '').strip() for v in (url, title, author, quote, note)]
    tags = [t.strip() for t in (tags.split(',') if isinstance(tags, str) else tags or []) if t and t.strip()]
    if url and urlparse(url).scheme not in ('http', 'https'):
        raise ValueError('The link must start with http:// or https://')
    if not url and not title and not note and not quote:
        raise ValueError('Nothing to save: add a link, a quote or a note.')
    is_note = not url and not title  # a bare note or idea: titled by its first line and tagged "note"
    if is_note:
        first = (note or quote).split('\n')[0].strip()
        title = first if len(first) <= 70 else re.sub(r'\s+\S*$', '', first[:68]) + '…'
        tags = tags + [t for t in ['note'] if t not in tags]
    key = same_link(url) if url else None
    existing = None if is_note else next((it for it in library() if it['saved'] and (
        (key and it['url'] and same_link(it['url']) == key) or (not key and it['title'].lower() == title.lower()))), None)
    if existing:
        full = os.path.join(ROOT, existing['path'])
        added = []
        if quote and quote not in existing['quotes']:
            add_insight(full, quote)
            added.append('quote')
        if note and note not in existing['note']:
            write_text(full, read_text(full).rstrip('\n') + '\n\n' + note + '\n')
            added.append('note')
        return {'path': existing['path'], 'created': False, 'added': added, 'title': existing['title']}
    if url and not (title and author):
        found = page_details(url)
        title, author = title or found['title'], author or found['author']
    title = title or (domain_of(url) + urlparse(url).path)
    stem = 'note_%s_%s' % (today().replace('-', ''), slugify(title, '_', 50)) if is_note else slugify(title, '_', 80)
    path, n = '%s/%s.md' % (LIBRARY, stem), 1
    while os.path.exists(os.path.join(ROOT, path)):
        n += 1
        path = '%s/%s_%d.md' % (LIBRARY, stem, n)
    q = lambda v: json.dumps(v, ensure_ascii=False)
    head = ['title: ' + q(title)]
    if url:
        head.append('link: ' + q(url))
    if author:
        head.append('author: ' + q(author))
    head += ['date_saved: ' + today(), 'tags: [%s]' % ', '.join(q(t) for t in tags)]
    if quote:
        head += ['insights:', ' - ' + q(quote)]
    write_text(os.path.join(ROOT, path), '---\n' + '\n'.join(head) + '\n---\n' + ('\n' + note + '\n' if note else ''))
    return {'path': path, 'created': True, 'added': ['quote'] if quote else [], 'title': title}


def library_pending():
    """Library files that are new or changed and not yet pushed to the site."""
    out = git('status', '--porcelain', '--untracked-files=all', '--', LIBRARY)[1]
    return [l.split(None, 1)[1].strip('"') for l in out.split('\n') if l.strip()]


def sync_library():
    """Commit the new and changed library files and push them, so they show on the site."""
    if branch() != 'master':
        return {'ok': False, 'log': 'The repo is on branch "%s". Switch to master first.' % branch()}
    pending = library_pending()
    if not pending:
        return {'ok': True, 'log': 'Nothing new to put on the site.', 'count': 0}
    paths = [LIBRARY] + ([CITED] if refresh_cited() else [])
    log = []
    message = 'Library: save %d item%s' % (len(pending), '' if len(pending) == 1 else 's')
    for step in (('add', '--', *paths), ('commit', '-m', message, '--', *paths), PULL, ('push', 'origin', 'master')):
        code, out = git(*step)
        log.append('$ git ' + ' '.join(step[:2]) + '\n' + out)
        if code:
            if step is PULL:
                git('rebase', '--abort')
            return {'ok': False, 'log': '\n\n'.join(log) + '\n\nThe files are saved, but this step failed, so they are not on the site yet.'}
    return {'ok': True, 'log': '\n\n'.join(log), 'count': len(pending)}
