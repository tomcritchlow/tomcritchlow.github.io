"""An MCP server (stdio) so agents can work on drafts and the library.

    python3 _tools/write.py --mcp

Agents can read, create and edit drafts in wiki/drafts/, search the library, and save links
and quotes into _library/. They cannot publish, commit or push: publishing is a button at tomcritchlow.com/write.
"""
import json, sys

import core

NAME, VERSION = 'tomcritchlow-writing', '1.0'
INSTRUCTIONS = ('Drafts and the library of tomcritchlow.com. Drafts are Markdown files in wiki/drafts/; the library is the '
                'links and quotes Tom has saved or cited. You can edit drafts and save to the library; you cannot publish. '
                'To quote a source in a draft, find it with search_library and insert the `quoteback` HTML it returns, '
                'with a blank line before and after.')


def tool(name, description, props=None, required=()):
    return {'name': name, 'description': description,
            'inputSchema': {'type': 'object', 'properties': props or {}, 'required': list(required)}}


S = {'type': 'string'}
PATH = dict(S, description='The draft, as list_drafts returns it, e.g. "wiki/drafts/2026-11-30-my-post.md".')
TOOLS = [
    tool('list_drafts', 'List the drafts in wiki/drafts/ (newest first) and the latest published posts.'),
    tool('read_draft', 'Read a draft (or a published post in _posts/): its title, subtitle and Markdown body.', {'path': PATH}, ['path']),
    tool('create_draft', 'Start a new draft. Returns its path.',
         {'title': S, 'subtitle': S, 'body': dict(S, description='Markdown, without front matter.')}, ['title']),
    tool('update_draft', 'Replace a draft\'s title, subtitle or whole body. Parts you leave out are kept. '
         'To change part of the text, prefer edit_draft.', {'path': PATH, 'title': S, 'subtitle': S, 'body': S}, ['path']),
    tool('edit_draft', 'Replace one passage in a draft\'s body. old_text must match exactly and appear once; '
         'read the draft first. Use an empty old_text to add new_text at the end.',
         {'path': PATH, 'old_text': S, 'new_text': S}, ['path', 'old_text', 'new_text']),
    tool('search_library', 'Search the saved and cited links and quotes. Every word must match the title, author, site, '
         'tags (as tag:name), note or a quote. An empty query lists the most recent. Each quote comes with ready-to-insert '
         '`quoteback` HTML, and each item with `link_markdown`.',
         {'query': S, 'limit': {'type': 'integer', 'description': 'How many to return (default 8).'},
          'quotes_only': {'type': 'boolean', 'description': 'Only sources that have a quote.'}}),
    tool('save_to_library', 'Save a link, a quote, or both, to the library as a file in _library/. If the page was saved '
         'before, the quote and note are added to its file. The title and author are looked up from the page when left out. '
         'Quote the source\'s words exactly. Saved items reach the site once the file is committed and pushed.',
         {'url': S, 'title': S, 'author': S, 'quote': dict(S, description='The exact words quoted, plain text.'),
          'note': dict(S, description='Tom\'s own note about it, Markdown.'), 'tags': {'type': 'array', 'items': S}}),
]


def call(name, a):
    if name == 'list_drafts':
        trim = lambda docs: [{'path': d['path'], 'title': d['title'], 'words': d['words']} for d in docs]
        return {'drafts': trim(core.listing(core.DRAFTS)), 'latest_posts': trim(core.listing(core.POSTS, 8))}
    if name == 'read_draft':
        full = core.safe(a['path'])
        title, subtitle, _, body = core.read_doc(full)
        return {'path': core.rel(full), 'title': title, 'subtitle': subtitle, 'body': body}
    if name == 'create_draft':
        return {'path': core.new_draft(a['title'], a.get('subtitle', ''), a.get('body', ''))}
    if name == 'update_draft':
        core.save_doc(a['path'], a.get('title'), a.get('subtitle'), a.get('body'), drafts_only=True)
        return {'ok': True, 'path': core.rel(core.safe(a['path'], True))}
    if name == 'edit_draft':
        full = core.safe(a['path'], drafts_only=True)
        body = core.read_doc(full)[3]
        old, new = a['old_text'], a['new_text']
        if not old:
            body = body.rstrip('\n') + '\n\n' + new
        else:
            n = body.count(old)
            if n != 1:
                raise ValueError('old_text appears %d times in the draft; it must appear exactly once.' % n)
            body = body.replace(old, new)
        core.save_doc(a['path'], body=body, drafts_only=True)
        return {'ok': True, 'path': core.rel(full), 'words': len(body.split())}
    if name == 'search_library':
        return core.search_library(a.get('query', ''), int(a.get('limit') or 8), bool(a.get('quotes_only')))
    if name == 'save_to_library':
        return core.save_to_library(a.get('url'), a.get('title'), a.get('author'), a.get('quote'), a.get('note'), a.get('tags'))
    raise ValueError('unknown tool: ' + name)


def serve():
    out = sys.stdout
    sys.stdout = sys.stderr  # nothing but protocol messages may reach the real stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict) or 'id' not in msg:
            continue  # notifications need no answer
        method, params = msg.get('method'), msg.get('params') or {}
        reply = {'jsonrpc': '2.0', 'id': msg['id']}
        if method == 'initialize':
            reply['result'] = {'protocolVersion': params.get('protocolVersion', '2024-11-05'), 'capabilities': {'tools': {}},
                               'serverInfo': {'name': NAME, 'version': VERSION}, 'instructions': INSTRUCTIONS}
        elif method == 'ping':
            reply['result'] = {}
        elif method == 'tools/list':
            reply['result'] = {'tools': TOOLS}
        elif method == 'tools/call':
            try:
                result = call(params.get('name'), params.get('arguments') or {})
                reply['result'] = {'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False, indent=1)}]}
            except Exception as e:
                reply['result'] = {'content': [{'type': 'text', 'text': '%s: %s' % (type(e).__name__, e)}], 'isError': True}
        else:
            reply['error'] = {'code': -32601, 'message': 'Method not found: %s' % method}
        out.write(json.dumps(reply, ensure_ascii=False) + '\n')
        out.flush()
