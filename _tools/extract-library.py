#!/usr/bin/env python3
"""Builds _data/cited.yml: every external source the blog posts cite.

Reads _posts/*.md (links, Quotebacks, embedded tweets, video and audio embeds)
and _library/*.md (to cross-reference hand-saved items), and writes one entry
per distinct external source. Standard library only, no network, and the output
is deterministic: running it twice gives a byte-identical file.

Usage: python3 _tools/extract-library.py            write _data/cited.yml, print stats
       python3 _tools/extract-library.py --check    print stats only, write nothing
"""
import hashlib
import html
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, unquote

ROOT = Path(__file__).resolve().parent.parent
POSTS = ROOT / "_posts"
LIBRARY = ROOT / "_library"
OUT = ROOT / "_data" / "cited.yml"

CONTEXT_MAX = 240
SELF_HOSTS = ("tomcritchlow.com", "tomcritchlow.github.io")
SHORT_HOSTS = {"t.co"}
TWITTER_HOSTS = {"twitter.com", "mobile.twitter.com", "m.twitter.com", "x.com"}
TWITTER_RESERVED = {
    "search", "hashtag", "home", "i", "intent", "share", "explore", "settings",
    "about", "tos", "privacy", "login", "signup", "compose", "messages", "notifications",
}
SINGLE_SEGMENT_PROFILE_HOSTS = {"instagram.com", "github.com", "facebook.com"}
PROFILE_RESERVED = {
    "about", "explore", "features", "pricing", "login", "signup", "search", "p", "tv",
    "reel", "topics", "trending", "marketplace", "sponsors", "collections", "events",
}
TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid", "ref_src",
    "ref_url", "_hsenc", "_hsmi", "mkt_tok", "cmpid", "src",
}
GENERIC_ANCHORS = {
    "here", "this", "that", "link", "this link", "this post", "this one", "this article",
    "this piece", "this thread", "this tweet", "this essay", "this video", "this talk",
    "post", "article", "piece", "thread", "tweet", "essay", "video", "source", "via",
    "read more", "more", "more here", "click here", "it", "one", "two", "three", "1", "2",
    "3", "wrote", "writes", "says", "said", "site", "website", "blog", "page", "original",
    "see here", "over here", "right here", "example", "examples", "another",
    "youtube video player", "embedded post", "vimeo", "youtube", "twitter",
}

S_OPEN, S_MID, S_CLOSE, T_OPEN, T_CLOSE = "\x01", "\x02", "\x03", "\x04", "\x05"
SENTINEL = re.compile(S_OPEN + r"(\d+)" + S_MID + r"([^\x01\x02\x03]*)" + S_CLOSE)


# ---------------------------------------------------------------- front matter

def split_front_matter(raw):
    """Returns (dict of simple top-level scalars, body)."""
    if not raw.startswith("---"):
        return {}, raw
    m = re.match(r"---[ \t]*\r?\n(.*?\r?\n)?---[ \t]*(?:\r?\n|$)", raw, re.S)
    if not m:
        raise ValueError("front matter is not closed")
    meta = {}
    for line in (m.group(1) or "").splitlines():
        km = re.match(r"([A-Za-z_][\w-]*):\s*(.*?)\s*$", line)
        if km:
            meta[km.group(1)] = unquote_scalar(km.group(2))
    return meta, raw[m.end():]


def unquote_scalar(v):
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return re.sub(r'\\(.)', lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), v[1:-1])
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return re.sub(r"\s+#.*$", "", v)


# ------------------------------------------------------------------------ urls

def clean_href(href):
    href = html.unescape(href or "").strip()
    if href.startswith("<") and href.endswith(">"):
        href = href[1:-1].strip()
    return href


def classify_href(href):
    """Returns (absolute url or None, reason skipped)."""
    if not href:
        return None, "empty"
    if href.startswith("#"):
        return None, "anchor"
    low = href.lower()
    if low.startswith("//"):
        href = "https:" + href
    elif re.match(r"www\.[\w-]+\.\w", low):
        href = "http://" + href
    elif re.match(r"[a-z][a-z0-9+.-]*:", low) and not low.startswith(("http://", "https://")):
        return None, low.split(":", 1)[0] + ":"
    elif not low.startswith(("http://", "https://")):
        return None, "relative"
    try:
        parts = urlsplit(href)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None, "malformed"
    if not host or "." not in host:
        return None, "malformed"
    if any(host == h or host.endswith("." + h) for h in SELF_HOSTS):
        return None, "self"
    return href, None


def bare_host(url):
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def tweet_parts(url):
    """(handle, status id) for a tweet URL, else None."""
    p = urlsplit(url)
    if bare_host(url) not in TWITTER_HOSTS:
        return None
    path = p.path
    if not path.strip("/") and p.fragment.startswith("!"):
        path = p.fragment[1:]
    m = re.match(r"/@?(\w{1,20})/status(?:es)?/(\d+)", path)
    return (m.group(1), m.group(2)) if m else None


def twitter_profile(url):
    p = urlsplit(url)
    if bare_host(url) not in TWITTER_HOSTS:
        return None
    path = p.path
    if not path.strip("/") and p.fragment.startswith("!"):
        path = p.fragment[1:]
    m = re.match(r"/@?(\w{1,20})/?$", path)
    if m and m.group(1).lower() not in TWITTER_RESERVED:
        return m.group(1)
    return None


def video_key(url):
    """A canonical key for a YouTube, Vimeo or Loom video, else None."""
    p = urlsplit(url)
    host = bare_host(url)
    segs = [s for s in p.path.split("/") if s]
    if host in ("youtube.com", "m.youtube.com", "youtube-nocookie.com"):
        if segs[:1] == ["watch"]:
            v = dict(parse_qsl(p.query)).get("v")
            return "youtube.com/watch?v=" + v if v else None
        if len(segs) >= 2 and segs[0] in ("embed", "v", "shorts", "live") and segs[1] != "videoseries":
            return "youtube.com/watch?v=" + segs[1]
    if host == "youtu.be" and segs:
        return "youtube.com/watch?v=" + segs[0]
    if host == "vimeo.com" and segs and segs[-1].isdigit():
        return "vimeo.com/" + segs[-1]
    if host == "player.vimeo.com" and len(segs) >= 2 and segs[0] == "video":
        return "vimeo.com/" + segs[1]
    if host == "loom.com" and len(segs) >= 2 and segs[0] in ("share", "embed"):
        return "loom.com/share/" + segs[1]
    return None


def normalise(url):
    """Key used only to decide that two written URLs are the same source."""
    tw = tweet_parts(url)
    if tw:
        return "twitter.com/%s/status/%s" % (tw[0].lower(), tw[1])
    prof = twitter_profile(url)
    if prof:
        return "twitter.com/" + prof.lower()
    vk = video_key(url)
    if vk:
        return vk
    p = urlsplit(url)
    host = bare_host(url)
    if host in TWITTER_HOSTS:
        host = "twitter.com"
    if p.port and p.port not in (80, 443):
        host += ":%d" % p.port
    path = p.path.rstrip("/")
    bc = re.match(r"/EmbeddedPlayer/.*?\b((?:album|track)=\d+)", path) if host == "bandcamp.com" else None
    if bc:   # the same player at another size or colour
        return "bandcamp.com/EmbeddedPlayer/" + bc.group(1)
    keep = []
    for part in p.query.split("&"):
        if not part:
            continue
        name = part.split("=", 1)[0].lower()
        if name.startswith("utm_") or name in TRACKING_PARAMS:
            continue
        if host == "twitter.com" and name in ("s", "t", "lang"):
            continue
        if host == "medium.com" and name == "source":
            continue
        if host.endswith(".substack.com") and name == "s":
            continue
        keep.append(part)
    return host + path + ("?" + "&".join(keep) if keep else "")


def display_url(url):
    """The URL as written, except that player/embed URLs of videos become watchable ones."""
    vk = video_key(url)
    host = bare_host(url)
    if vk and (host in ("youtube-nocookie.com", "player.vimeo.com")
               or "/embed/" in urlsplit(url).path):
        return "https://www." + vk if vk.startswith(("youtube", "loom")) else "https://" + vk
    # safe to drop straight into an href
    return url.replace(" ", "%20").replace('"', "%22").replace("<", "%3C").replace(">", "%3E")


def profile_flag(url):
    if twitter_profile(url):
        return True
    p = urlsplit(url)
    host = bare_host(url)
    segs = [s for s in p.path.split("/") if s]
    if host.endswith("linkedin.com") and len(segs) == 2 and segs[0] in ("in", "pub"):
        return True
    if host in SINGLE_SEGMENT_PROFILE_HOSTS and len(segs) == 1 and segs[0].lower() not in PROFILE_RESERVED:
        return True
    if len(segs) == 1 and re.match(r"@[\w.-]+$", segs[0]):
        return True
    return False


def make_id(norm):
    domain = norm.split("/", 1)[0].split("?", 1)[0].split(":", 1)[0]
    slug = re.sub(r"[^a-z0-9]+", "-", domain).strip("-")
    return slug + "-" + hashlib.sha1(norm.encode("utf-8")).hexdigest()[:8]


# ------------------------------------------------------------------------ text

def squash(s):
    return re.sub(r"[\s\u0085   ​﻿]+", " ", s).strip()


def html_to_text(s):
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.S)
    s = re.sub(r"<(script|style)\b.*?</\1\s*>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<img\b[^>]*>", " ", s, flags=re.I)
    s = INLINE_TAG.sub("", s)
    s = re.sub(r"<[^>]+>", " ", s)
    return squash(html.unescape(s))


# inline tags vanish without leaving a space, so "<em>word</em>." does not become "word ."
INLINE_TAG = re.compile(r"</?(?:a|em|i|b|strong|span|u|s|strike|del|ins|mark|code|sup|sub|small|abbr|font)\b[^<>]*>", re.I)


def maybe_percent_decode(s):
    """Quotebacks sometimes store data-title percent-encoded."""
    if re.search(r"%[0-9A-Fa-f]{2}", s or ""):
        try:
            return unquote(s, errors="strict")
        except UnicodeDecodeError:
            return s
    return s


def md_to_text(s):
    """Markdown/HTML fragment to plain text. Sentinels and target markers pass through."""
    s = INLINE_TAG.sub("", s)
    s = re.sub(r"<[a-zA-Z/!][^<>]*>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\{:[^}\n]*\}", " ", s)                    # kramdown attribute lists
    s = re.sub(r"\[\^[^\]\s]+\]:?", " ", s)                 # footnote markers
    s = re.sub(r"(?m)^[ \t]*(?:>[ \t]*)+", "", s)           # blockquote markers
    s = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+", "", s)           # headings
    s = re.sub(r"(?m)^[ \t]*(?:[-*+]|\d{1,3}[.)])[ \t]+", "", s)  # list markers
    s = re.sub(r"(?m)^[ \t]*(?:[-*_][ \t]*){3,}$", " ", s)  # rules
    s = s.replace("`", "")
    s = re.sub(r"\*+", "", s)
    s = re.sub(r"(?<![\w/])_{1,3}(?=\S)(.+?)(?<=\S)_{1,3}(?![\w/])", r"\1", s)
    s = s.replace("~~", "")
    s = re.sub(r"\\([\\`*_{}\[\]()#+.!|-])", r"\1", s)
    return squash(s)


def truncate(s, limit=CONTEXT_MAX):
    if len(s) <= limit:
        return s
    cut = s[:limit - 1]
    sp = cut.rfind(" ")
    if sp > limit * 0.6:
        cut = cut[:sp]
    return cut.rstrip(" ,;:-") + "…"


def lead_in(s, limit):
    """The end of a passage, cut at a word boundary."""
    if len(s) <= limit:
        return s
    tail = s[-(limit - 1):]
    return "…" + tail[tail.find(" ") + 1:]


SENT_SPLIT = re.compile(r"(?<=[.!?…])[\"”’')\]]*\s+(?=[\"“‘(\[\x04]*[A-Z0-9])")


def context_around(plain):
    """plain holds one T_OPEN..T_CLOSE pair around the link text. Returns the sentence
    (or line) around it, at most CONTEXT_MAX characters."""
    pos = plain.find(T_OPEN)
    clean = plain.replace(T_OPEN, "").replace(T_CLOSE, "")
    if pos < 0:
        return truncate(squash(clean))
    end = plain.find(T_CLOSE) - 1
    end = max(end, pos)
    if len(clean) <= CONTEXT_MAX:
        return squash(clean)
    # sentence spans over the clean text
    spans, start = [], 0
    for m in SENT_SPLIT.finditer(clean):
        spans.append((start, m.start() + len(m.group(0)) - len(m.group(0).lstrip())))
        start = m.end()
    spans.append((start, len(clean)))
    spans = [(a, b) for a, b in spans if b > a]
    idx = next((i for i, (a, b) in enumerate(spans) if a <= pos < b), len(spans) - 1)
    lo = hi = idx
    a, b = spans[lo][0], spans[hi][1]
    # a link that runs past the sentence end pulls in the following sentences
    while hi + 1 < len(spans) and end > b and spans[hi + 1][1] - a <= CONTEXT_MAX:
        hi += 1
        b = spans[hi][1]
    # short sentences borrow neighbours for meaning
    while b - a < 90:
        grew = False
        if lo > 0 and b - spans[lo - 1][0] <= CONTEXT_MAX:
            lo -= 1
            a = spans[lo][0]
            grew = True
        if b - a < 90 and hi + 1 < len(spans) and spans[hi + 1][1] - a <= CONTEXT_MAX:
            hi += 1
            b = spans[hi][1]
            grew = True
        if not grew:
            break
    if b - a <= CONTEXT_MAX:
        return squash(clean[a:b])
    # one long sentence: window around the link, cut at word boundaries
    link_len = min(end - pos, CONTEXT_MAX - 40)
    room = CONTEXT_MAX - link_len - 2
    wa = max(a, pos - room // 2)
    wb = min(b, wa + CONTEXT_MAX - 2)
    wa = max(a, min(wa, wb - (CONTEXT_MAX - 2)))
    out = clean[wa:wb]
    if wa > a:
        sp = out.find(" ")
        if 0 <= sp < 30:
            out = out[sp + 1:]
        out = "…" + out.lstrip(" ,;:")
    if wb < b:
        sp = out.rfind(" ")
        if sp > len(out) - 30:
            out = out[:sp]
        out = out.rstrip(" ,;:-") + "…"
    return squash(out)


# --------------------------------------------------------------------- parsing

ATTR = r"""\b%s\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))"""


def attr(tag, name):
    m = re.search(ATTR % re.escape(name), tag, re.I | re.S)
    if not m:
        return None
    return html.unescape(next(g for g in m.groups() if g is not None))


FENCE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")


def strip_code(body):
    """Drops fenced and Liquid-highlight code blocks and inline code spans."""
    out, fence = [], None
    for line in body.split("\n"):
        m = FENCE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
                fence = None
            out.append("")
            continue
        # a fence opener has no closing run later on the same line (that is inline code)
        if m and m.group(1)[0] not in m.group(2):
            fence = m.group(1)
            out.append("")
            continue
        out.append(line)
    if fence:
        raise ValueError("unclosed code fence")
    text = "\n".join(out)
    text = re.sub(r"\{%-?\s*highlight\b.*?%\}.*?\{%-?\s*endhighlight\s*-?%\}", "\n\n", text, flags=re.S)
    # inline code that is not prose: keep long backticked passages (used here as callouts)
    def code_span(m):
        inner = m.group(2)
        return inner if len(inner) > 120 else " "
    return re.sub(r"(`+)(?!`)(.+?)(?<!`)\1(?!`)", code_span, text)


def expand_liquid(body):
    """Keeps the HTML passed to includes (sidenotes carry links), drops other tags."""
    def include(m):
        inner = m.group(1)
        cm = re.search(r'content\s*=\s*"((?:[^"\\]|\\.)*)"', inner, re.S) or \
            re.search(r"content\s*=\s*'((?:[^'\\]|\\.)*)'", inner, re.S)
        return "\n\n" + cm.group(1) + "\n\n" if cm else " "
    body = re.sub(r"\{%-?\s*include\b(.*?)-?%\}", include, body, flags=re.S)
    body = re.sub(r"\{%-?\s*comment\s*-?%\}.*?\{%-?\s*endcomment\s*-?%\}", " ", body, flags=re.S)
    body = re.sub(r"\{%.*?%\}", " ", body, flags=re.S)
    return re.sub(r"\{\{.*?\}\}", " ", body, flags=re.S)


MD_LINK = re.compile(
    r"\[((?:[^\[\]\x01-\x03]|\x01\d+\x02[^\x01-\x03]*\x03|\[[^\[\]]*\])*)\]"
    r"\(\s*(<[^<>\n]*>|[^()\s]*(?:\([^()\s]*\)[^()\s]*)*)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?\s*\)"
)
MD_IMAGE = re.compile(
    r"!\[((?:[^\[\]]|\[[^\[\]]*\])*)\]"
    r"\(\s*(?:<[^<>\n]*>|[^()\s]*(?:\([^()\s]*\)[^()\s]*)*)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)"
)
# kramdown-unfriendly but present: a destination with spaces in it, e.g. a search URL
MD_LINK_SPACED = re.compile(r"\[((?:[^\[\]\x01-\x03]|\[[^\[\]]*\])*)\]\(\s*(https?://[^()\n\x01-\x03]*?)\s*\)")
BARE_URL = re.compile(r"(?<![\w/@.])(?:https?://|www\.(?=[\w-]+\.\w))[^\s<>\x01-\x05\"“”]+", re.I)
BLOCK_START = re.compile(r"[ \t]*(?:[-*+][ \t]+|\d{1,3}[.)][ \t]+|#{1,6}[ \t]|\[\^[^\]]+\]:)")


class Post:
    def __init__(self, path):
        self.path = path
        m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})-(.+)\.(?:md|markdown|html)$", path.name)
        if not m:
            raise ValueError("filename has no date")
        y, mo, d, slug = m.groups()
        # Jekyll's "pretty" slugify: anything outside letters, digits and ._~!$&'()+,;=@ becomes a hyphen
        slug = re.sub(r"[^\w.~!$&'()+,;=@]+", "-", slug).strip("-")
        self.date = "%s-%02d-%02d" % (y, int(mo), int(d))
        self.url = "/%s/%02d/%02d/%s/" % (y, int(mo), int(d), slug)
        self.meta, self.body = split_front_matter(path.read_text(encoding="utf-8"))
        self.title = squash(self.meta.get("title", "")) or slug
        self.mentions = []   # dicts: url, via, text, context, quote, title, author, name
        self.skipped = Counter()
        self.notes = []

    def add(self, href, via, text="", context="", **extra):
        url, reason = classify_href(clean_href(href))
        if not url:
            self.skipped[reason] += 1
            return False
        self.mentions.append(dict(url=url, via=via, text=squash(text), context=context, **extra))
        return True

    # -- quoted material -------------------------------------------------

    def inner_links(self, fragment, via, context, skip_norm=None):
        for m in re.finditer(r"<a\b([^>]*)>(.*?)</a\s*>", fragment, re.S | re.I):
            href = attr(m.group(1), "href")
            if href is None:
                continue
            url, _ = classify_href(clean_href(href))
            if url and skip_norm and normalise(url) == skip_norm:
                continue
            self.add(href, via, html_to_text(m.group(2)), context)

    def hole(self, text):
        """An embed with no text of its own (an image Quoteback, a bare tweet link) leaves a
        marker so the paragraph before it can stand in as its context."""
        return "\n\n" if text else "\n\n\x06%d\x06\n\n" % (len(self.mentions) - 1)

    def take_quoteback(self, m):
        tag, inner = m.group(1), m.group(2)
        cite = attr(tag, "cite")
        quoted = re.split(r"<footer\b", inner, maxsplit=1, flags=re.I)[0]
        text = html_to_text(quoted)
        label = "%s: quoteback" % self.path.name
        if not cite:
            self.notes.append(label + " without cite")
            return "\n\n"
        if not text:
            self.notes.append(label + " with no quoted text (%s)" % cite)
        ok = self.add(cite, "quote", "", truncate(text), quote=text, quoteback=True,
                      title=squash(maybe_percent_decode(attr(tag, "data-title") or "")),
                      author=squash(maybe_percent_decode(attr(tag, "data-author") or "")))
        if not ok:
            self.notes.append(label + " cites a non-external URL (%s)" % cite)
            return "\n\n"
        hole = self.hole(text)
        self.inner_links(quoted, "in-quote", truncate(text), normalise(self.mentions[-1]["url"]))
        return hole

    def take_tweet(self, m):
        inner = m.group(2)
        status = None
        for am in re.finditer(r"<a\b([^>]*)>", inner, re.I):
            href = clean_href(attr(am.group(1), "href") or "")
            url, _ = classify_href(href)
            if url and tweet_parts(url):
                status = (url, am)
        label = "%s: embedded tweet" % self.path.name
        if not status:
            self.notes.append(label + " without a status link")
            self.inner_links(inner, "in-tweet", truncate(html_to_text(inner)))
            return "\n\n"
        url, am = status
        pm = re.search(r"<p\b[^>]*>(.*)</p\s*>", inner, re.S | re.I)
        body = pm.group(1) if pm else inner[:am.start()]
        text = html_to_text(re.sub(r"<br\s*/?>", " ", body, flags=re.I))
        tail = html_to_text(inner[pm.end():am.start()]) if pm else ""
        nm = re.match(r"[—–-]*\s*(.*?)\s*\(@(\w+)\)\s*$", tail)
        if not text:
            self.notes.append(label + " with no text (%s)" % url)
        self.add(url, "tweet", "", truncate(text), quote=text, name=nm.group(1) if nm else "")
        hole = self.hole(text)
        self.inner_links(body, "in-tweet", truncate(text), normalise(url))
        return hole

    def take_cited_blockquote(self, m):
        tag, inner = m.group(1), m.group(2)
        cite = attr(tag, "cite")
        text = html_to_text(re.split(r"<footer\b", inner, maxsplit=1, flags=re.I)[0])
        if cite and text and self.add(cite, "quote", "", truncate(text), quote=text):
            self.inner_links(inner, "in-quote", truncate(text), normalise(self.mentions[-1]["url"]))
            return "\n\n"
        return m.group(0)

    # -- ordinary prose --------------------------------------------------

    def scan(self):
        for key, phrase in (("reply", "In reply to"), ("redirect", "Published elsewhere:")):
            if self.meta.get(key):
                self.add(self.meta[key], key, "", "%s %s" % (phrase, self.meta[key]))

        body = self.body.replace("\r\n", "\n")
        body = re.sub(r"<!--.*?-->", " ", body, flags=re.S)
        body = strip_code(body)
        body = expand_liquid(body)
        body = re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", " ", body, flags=re.S | re.I)
        body = re.sub(r"<(?:script|link|meta)\b[^>]*>", " ", body, flags=re.I)

        bq = r"<blockquote\b([^>]*%s[^>]*)>(.*?)</blockquote\s*>"
        body = re.sub(bq % r"class\s*=\s*[\"'][^\"']*\bquoteback\b", self.take_quoteback, body, flags=re.S | re.I)
        body = re.sub(bq % r"class\s*=\s*[\"'][^\"']*\btwitter-tweet\b", self.take_tweet, body, flags=re.S | re.I)
        body = re.sub(bq % r"\bcite\s*=", self.take_cited_blockquote, body, flags=re.S | re.I)
        if re.search(r"class\s*=\s*[\"'][^\"']*\b(quoteback|twitter-tweet)\b", body):
            self.notes.append("%s: an unclosed quoteback or tweet blockquote was left as prose" % self.path.name)

        previous = ""
        for block in self.blocks(body):
            hm = re.fullmatch(r"\s*\x06(\d+)\x06\s*", block)
            if hm:
                self.mentions[int(hm.group(1))]["context"] = lead_in(previous, CONTEXT_MAX)
                continue
            previous = self.scan_block(block.replace("\x06", " "), previous) or previous

    @staticmethod
    def blocks(body):
        """Paragraph-sized units: blank-line separated, with list items and headings split out."""
        for chunk in re.split(r"\n[ \t]*\n", body):
            current = []
            for line in chunk.split("\n"):
                if current and BLOCK_START.match(line):
                    yield "\n".join(current)
                    current = []
                current.append(line)
            if current and "".join(current).strip():
                yield "\n".join(current)

    def scan_block(self, block, previous=""):
        """Records the links in one block and returns the block's plain text."""
        found = []   # (href, via, anchor text)

        def hold(href, via, text):
            found.append((href, via, text))
            return "%s%d%s%s%s" % (S_OPEN, len(found) - 1, S_MID, re.sub(r"[\x01-\x05]", "", text), S_CLOSE)

        def plain_of(fragment):
            return md_to_text(SENTINEL.sub(lambda s: s.group(2), fragment))

        def html_anchor(m):
            href = attr(m.group(1), "href")
            inner = m.group(2)
            alt = " ".join(a for a in (attr(t, "alt") for t in re.findall(r"<img\b[^>]*>", inner, re.I)) if a)
            text = plain_of(MD_IMAGE.sub(lambda i: i.group(1), inner)) or alt
            if href is None:
                return text
            return hold(href, "link", text)

        def iframe(m):
            src = attr(m.group(1), "src")
            if not src:
                return " "
            return " " + hold(src, "embed", squash(attr(m.group(1), "title") or "")) + " "

        def md_link(m):
            return hold(m.group(2), "link", plain_of(m.group(1)))

        def autolink(m):
            return hold(m.group(1), "link", "")

        text = re.sub(r"<a\b([^>]*)>(.*?)</a\s*>", html_anchor, block, flags=re.S | re.I)
        text = re.sub(r"<iframe\b([^>]*)>(?:\s*</iframe\s*>)?", iframe, text, flags=re.S | re.I)
        text = re.sub(r"<(?:embed|video|source|audio|object|img)\b[^>]*>", " ", text, flags=re.I)
        text = MD_IMAGE.sub(lambda m: m.group(1) if m.group(1).strip() else " ", text)
        # twice, so a link whose text holds another link or image still resolves
        text = MD_LINK.sub(md_link, text)
        text = MD_LINK.sub(md_link, text)
        text = MD_LINK_SPACED.sub(md_link, text)
        text = re.sub(r"<((?:https?://|www\.)[^<>\s]+)>", autolink, text, flags=re.I)
        if re.search(r"\]\(\s*<?(?:https?:)?//", text):
            self.notes.append("%s: Markdown link syntax left unparsed: %s"
                              % (self.path.name, truncate(squash(SENTINEL.sub(lambda s: s.group(2), text)), 100)))

        def bare(m):
            url = m.group(0)
            trail = ""
            while url and (url[-1] in ".,;:!?'*_’…" or
                           (url[-1] == ")" and url.count("(") < url.count(")")) or
                           (url[-1] == "]" and url.count("[") < url.count("]"))):
                trail = url[-1] + trail
                url = url[:-1]
            if not re.search(r"\.\w", url):
                return m.group(0)
            return hold(url, "link", "") + trail

        parts, last = [], 0
        for s in SENTINEL.finditer(text):
            parts.append(BARE_URL.sub(bare, text[last:s.start()]))
            parts.append(s.group(0))
            last = s.end()
        parts.append(BARE_URL.sub(bare, text[last:]))
        text = "".join(parts)

        whole = md_to_text(SENTINEL.sub(
            lambda s: s.group(2) or (found[int(s.group(1))][0] if found[int(s.group(1))][1] == "link" else ""), text))
        for i, (href, via, anchor) in enumerate(found):
            def mark(s, i=i):
                shown = s.group(2)
                if int(s.group(1)) == i:
                    return T_OPEN + (shown or "") + T_CLOSE
                if not shown and found[int(s.group(1))][1] == "link":
                    return found[int(s.group(1))][0]   # bare URL: show it
                return shown
            plain = md_to_text(SENTINEL.sub(mark, text))
            if not anchor and via == "link":
                plain = plain.replace(T_OPEN, T_OPEN + clean_href(href))
            context = context_around(plain)
            # a line that is only "source" or "link" says nothing: lead in with the text before it
            if previous and len(context) <= 24 and anchor_score(context) == 0 \
                    and not re.match(r"(?:https?://|www\.)", context, re.I):
                context = lead_in(previous, CONTEXT_MAX - len(context) - 1) + " " + context
            self.add(href, via, anchor, context)
        return whole


# -------------------------------------------------------------------- collecting

VIA_RANK = {"quote": 0, "tweet": 0, "embed": 1, "link": 2, "reply": 3, "redirect": 3, "in-quote": 4, "in-tweet": 4}
DIRECT = {"quote", "tweet", "embed", "link", "reply", "redirect"}


def anchor_score(text):
    t = squash(text)
    low = t.lower().strip(" .,:;!?\"'“”‘’()[]")
    if len(low) < 3 or low in GENERIC_ANCHORS:
        return 0
    if re.match(r"(?:https?://|www\.)\S+$", low) or re.match(r"[\w.-]+\.[a-z]{2,}(?:/\S*)?…?$", low):
        return 0
    if re.match(r"@\w+$", low):
        return 1
    words = len(low.split())
    score = min(len(t), 70) + min(words, 6) * 4
    if len(t) > 110:
        score -= (len(t) - 110) // 2 + 30   # a whole sentence used as link text
    if t[:1].isupper():
        score += 3
    return max(score, 1)


def read_library():
    saved, body_links, items = {}, {}, {}
    for path in sorted(LIBRARY.glob("*.md")):
        meta, body = split_front_matter(path.read_text(encoding="utf-8"))
        items[path.stem] = dict(title=squash(meta.get("title", "")), author=squash(meta.get("author", "")))
        link, _ = classify_href(clean_href(meta.get("link", "")))
        if link:
            saved.setdefault(normalise(link), path.stem)
        for m in list(MD_LINK.finditer(body)) + list(re.finditer(r"()href=[\"']([^\"']+)", body)):
            url, _ = classify_href(clean_href(m.group(2)))
            if url:
                body_links.setdefault(normalise(url), path.stem)
    return saved, body_links, items


def collect():
    posts, failed = [], []
    for path in sorted(POSTS.iterdir()):
        if path.suffix not in (".md", ".markdown", ".html"):
            continue
        try:
            post = Post(path)
            post.scan()
            posts.append(post)
        except Exception as exc:   # one bad post must not sink the run
            failed.append("%s: %s: %s" % (path.name, type(exc).__name__, exc))
    posts.sort(key=lambda p: (p.date, p.url))

    sources, order = {}, []
    for post in posts:
        for seq, men in enumerate(post.mentions):
            norm = normalise(men["url"])
            src = sources.get(norm)
            if src is None:
                src = sources[norm] = dict(norm=norm, url=None, mentions=[])
                order.append(norm)
            src["mentions"].append((post, seq, men))

    saved, library_body, library = read_library()
    entries = []
    for norm in order:
        src = sources[norm]
        mentions = src["mentions"]
        # the first *direct* mention gives the URL as written; quoted material is a fallback
        direct = [x for x in mentions if x[2]["via"] in DIRECT]
        first_url = (direct or mentions)[0][2]["url"]
        url = display_url(first_url)
        tw = tweet_parts(first_url)
        prof = twitter_profile(first_url)
        has_quote = any(m["via"] == "quote" and m.get("quote") for _, _, m in mentions)
        lib = library.get(saved.get(norm, ""), {})
        if tw:
            kind = "tweet"
        elif has_quote:
            kind = "quote"
        elif video_key(first_url):
            kind = "video"
        else:
            kind = "link"

        title = next((m["title"] for _, _, m in mentions if m.get("title")), "")
        if not title and anchor_score(lib.get("title", "")) > 1 and not lib["title"].isdigit():
            title = lib["title"]
        if not title:
            best = (0, "")
            for _, _, m in (direct or mentions):
                sc = anchor_score(m["text"])
                if sc > best[0]:
                    best = (sc, m["text"])
            title = truncate(best[1], 140)
        author = next((m["author"] for _, _, m in mentions if m.get("author")), "") or lib.get("author", "")
        name = next((m["name"] for _, _, m in mentions if m.get("name")), "")
        if tw:
            if author and not name and not author.startswith("@"):
                name = author
            author = "@" + tw[0]
        elif prof:
            author = "@" + prof

        quotes, seen_q = [], set()
        for post, _, m in mentions:
            q = m.get("quote")
            if q and (q, post.url) not in seen_q:
                seen_q.add((q, post.url))
                quotes.append(dict(text=q, post=post.url))

        cited, by_post = [], {}
        for post, seq, m in mentions:
            cur = by_post.get(post.url)
            if cur is None:
                by_post[post.url] = dict(post=post, men=m, count=1)
                cited.append(by_post[post.url])
            else:
                cur["count"] += 1
                if VIA_RANK[m["via"]] < VIA_RANK[cur["men"]["via"]]:
                    cur["men"] = m

        entry = dict(
            id=make_id(norm), url=url, domain=bare_host(url), kind=kind, title=title, author=author,
            name=name, short=bare_host(url) in SHORT_HOSTS, profile=profile_flag(first_url),
            embed=any(m["via"] == "embed" for _, _, m in mentions),
            indirect=not direct, saved=saved.get(norm, ""), in_library_body=library_body.get(norm, ""),
            quotes=quotes, cited=cited, norm=norm,
            first=cited[0]["post"].date, last=cited[-1]["post"].date,
        )
        entries.append(entry)

    ids = Counter(e["id"] for e in entries)
    clash = [i for i, n in ids.items() if n > 1]
    if clash:
        raise SystemExit("id collision: %s" % ", ".join(clash))
    return posts, failed, entries, saved


# ------------------------------------------------------------------------ yaml

def ystr(s):
    """A double-quoted YAML scalar: always quoted, so no value can be read as another type."""
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif o < 0x20 or o == 0x7f or 0x80 <= o <= 0x9f or o in (0x2028, 0x2029, 0xfeff) or 0xd800 <= o <= 0xdfff:
            out.append("\\u%04x" % o if o <= 0xffff else "\\U%08x" % o)
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def render(entries):
    L = [
        "# Every external source cited in the blog posts: links, Quotebacks, tweets and embeds.",
        "# Generated by _tools/extract-library.py from _posts and _library. Do not edit by hand;",
        "# re-run the script instead. Sorted by first citation, then by order within the post.",
    ]
    for e in entries:
        L.append("- id: " + ystr(e["id"]))
        L.append("  url: " + ystr(e["url"]))
        L.append("  domain: " + ystr(e["domain"]))
        L.append("  kind: " + ystr(e["kind"]))
        L.append("  title: " + ystr(e["title"]))
        L.append("  author: " + ystr(e["author"]))
        if e["name"]:
            L.append("  author_name: " + ystr(e["name"]))
        for flag in ("short", "profile", "embed", "indirect"):
            if e[flag]:
                L.append("  %s: true" % flag)
        if e["saved"]:
            L.append("  saved: " + ystr(e["saved"]))
        L.append("  first_cited: " + ystr(e["first"]))
        L.append("  last_cited: " + ystr(e["last"]))
        L.append("  cites: %d" % len(e["cited"]))
        if e["quotes"]:
            L.append("  quotes:")
            for q in e["quotes"]:
                L.append("    - text: " + ystr(q["text"]))
                L.append("      post: " + ystr(q["post"]))
        else:
            L.append("  quotes: []")
        L.append("  cited_in:")
        for c in e["cited"]:
            L.append("    - url: " + ystr(c["post"].url))
            L.append("      title: " + ystr(c["post"].title))
            L.append("      date: " + ystr(c["post"].date))
            if c["men"]["via"] != "link":
                L.append("      via: " + ystr(c["men"]["via"]))
            L.append("      context: " + ystr(c["men"]["context"]))
    return "\n".join(L) + "\n"


# ----------------------------------------------------------------------- stats

def stats(posts, failed, entries, saved):
    kinds = Counter(e["kind"] for e in entries)
    browse = [e for e in entries if not (e["short"] or e["profile"] or e["indirect"])]
    skipped = Counter()
    for p in posts:
        skipped.update(p.skipped)
    notes = [n for p in posts for n in p.notes]
    quotebacks = sum(1 for p in posts for m in p.mentions if m.get("quoteback"))
    qb_posts = len({p.url for p in posts for m in p.mentions if m.get("quoteback")})
    tweets = sum(1 for p in posts for m in p.mentions if m["via"] == "tweet")
    out = []
    out.append("Posts read: %d (%d with at least one external source)"
               % (len(posts), sum(1 for p in posts if p.mentions)))
    out.append("Distinct sources: %d" % len(entries))
    out.append("  by kind: " + ", ".join("%s %d" % (k, kinds[k]) for k in ("link", "quote", "tweet", "video")))
    out.append("  domains: %d" % len({e["domain"] for e in entries}))
    out.append("  cited in 2+ posts: %d" % sum(1 for e in entries if len(e["cited"]) > 1))
    out.append("  main browse set (not short, profile or indirect): %d across %d domains"
               % (len(browse), len({e["domain"] for e in browse})))
    out.append("Quotes: %d in total (%d Quotebacks in %d posts, %d embedded tweets); %d sources carry a quote"
               % (sum(len(e["quotes"]) for e in entries), quotebacks, qb_posts, tweets,
                  sum(1 for e in entries if e["quotes"])))
    out.append("Flags: short %d, profile %d, embed %d, indirect (only inside quoted material) %d"
               % tuple(sum(1 for e in entries if e[f]) for f in ("short", "profile", "embed", "indirect")))
    out.append("Library: %d hand-saved links, %d also cited in a post (saved:); %d more appear only in a library item's body"
               % (len(saved), sum(1 for e in entries if e["saved"]),
                  sum(1 for e in entries if e["in_library_body"] and not e["saved"])))
    out.append("Titles: %d sources have none" % sum(1 for e in entries if not e["title"]))
    out.append("Links left out: " + (", ".join("%s %d" % kv for kv in sorted(skipped.items())) or "none"))
    out.append("Posts that failed to parse: %d" % len(failed))
    out.extend("  " + f for f in failed)
    out.append("Notes: %d" % len(notes))
    out.extend("  " + n for n in notes)
    return "\n".join(out)


def main():
    posts, failed, entries, saved = collect()
    if "--check" not in sys.argv[1:]:
        OUT.parent.mkdir(exist_ok=True)
        OUT.write_text(render(entries), encoding="utf-8", newline="\n")
        print("Wrote %s" % OUT.relative_to(ROOT))
    print(stats(posts, failed, entries, saved))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
