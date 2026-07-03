#!/usr/bin/env python3
'''Download Wayback Machine snapshots as self-contained HTML files.

Fetches each archived page, inlines images/CSS as data URIs, and writes
one standalone file per site into the wayback/ directory so the
birthday page can embed them locally with no archive.org dependency.
'''
import base64
import mimetypes
import re
import sys
import time
import urllib.request
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent.parent / 'wayback'

# Exact snapshot URLs (nearest captures to 2002-07-03), resolved ahead
# of time from web.archive.org redirects.
SITES = {
    'google': 'https://web.archive.org/web/20020702204258if_/http://www.google.com/',
    'yahoo': 'https://web.archive.org/web/20020702205219if_/http://www.yahoo.com/',
    'wikipedia': 'https://web.archive.org/web/20020928181341if_/http://www.wikipedia.org/',
    'amazon': 'https://web.archive.org/web/20020721100054if_/http://www.amazon.com/',
    'ebay': 'https://web.archive.org/web/20020727163503if_/http://ebay.com/',
    'apple': 'https://web.archive.org/web/20020606021753if_/http://www.apple.com/',
    'cnn': 'https://web.archive.org/web/20020702204414if_/http://www.cnn.com/',
    'cartoonnetwork': 'https://web.archive.org/web/20020720014603if_/http://cartoonnetwork.com/',
}

ARCHIVE = 'https://web.archive.org'
ASSET_EXT = re.compile(
    r'\.(gif|jpe?g|png|bmp|ico|css|js)(\?.*)?$', re.IGNORECASE)
ATTR_RE = re.compile(
    r'''(src|href|background)\s*=\s*(["'])(.*?)\2''',
    re.IGNORECASE | re.DOTALL)
CSS_URL_RE = re.compile(r'url\(\s*["\']?([^"\')]+)["\']?\s*\)')


def fetch(url, tries=5, timeout=60):
    for attempt in range(tries):
        try:
            # Politeness delay so archive.org doesn't rate-limit us.
            time.sleep(1.5)
            req = urllib.request.Request(
                url, headers={'User-Agent': 'Mozilla/5.0 (birthday-cache)'})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(), resp.headers.get_content_type()
        except Exception as exc:
            is_rate_limit = '503' in str(exc) or 'reset' in str(exc).lower()
            wait = 45 if is_rate_limit else 5 * (attempt + 1)
            print(f'    retry {attempt + 1} for {url[:90]}: {exc} '
                  f'(waiting {wait}s)', flush=True)
            time.sleep(wait)
    return None, None


def absolutize(url, page_url):
    url = url.strip()
    if url.startswith(('data:', 'mailto:', 'javascript:', '#')):
        return None
    if url.startswith('//'):
        return 'https:' + url
    if url.startswith('/'):
        return ARCHIVE + url
    if url.startswith('http'):
        return url
    return urllib.request.urljoin(page_url, url)


def to_data_uri(data, ctype, url):
    if not ctype or ctype == 'application/octet-stream':
        guess = mimetypes.guess_type(url.split('?')[0])[0]
        ctype = guess or 'application/octet-stream'
    b64 = base64.b64encode(data).decode('ascii')
    return f'data:{ctype};base64,{b64}'


def inline_css(css_text, page_url, cache):
    def repl(m):
        full = absolutize(m.group(1), page_url)
        if not full:
            return m.group(0)
        uri = fetch_asset(full, cache)
        return f'url({uri})' if uri else m.group(0)
    return CSS_URL_RE.sub(repl, css_text)


def fetch_asset(url, cache, page_url=None):
    '''Fetch an asset once and return it as a data URI (cached).'''
    if url in cache:
        return cache[url]
    data, ctype = fetch(url, tries=3, timeout=30)
    if data is None:
        cache[url] = None
        return None
    is_css = url.split('?')[0].lower().endswith('.css') or \
        (ctype or '').startswith('text/css')
    if is_css:
        css = data.decode('utf-8', errors='replace')
        css = inline_css(css, page_url or url, cache)
        uri = ('data:text/css;base64,' +
               base64.b64encode(css.encode()).decode('ascii'))
    else:
        uri = to_data_uri(data, ctype, url)
    cache[url] = uri
    return uri


def process(name, page_url):
    print(f'[{name}] fetching page...', flush=True)
    data, _ = fetch(page_url)
    if data is None:
        print(f'[{name}] FAILED to fetch page', flush=True)
        return False
    html = data.decode('utf-8', errors='replace')
    cache = {}
    stats = {'inlined': 0, 'failed': 0}

    def repl(m):
        attr, quote, raw = m.group(1), m.group(2), m.group(3)
        full = absolutize(raw, page_url)
        if not full:
            return m.group(0)
        is_asset = ASSET_EXT.search(full.split('?')[0]) or '/im_/' in full
        if attr.lower() in ('src', 'background') or (
                attr.lower() == 'href' and is_asset and
                full.split('?')[0].lower().endswith(
                    ('.css', '.gif', '.jpg', '.jpeg', '.png', '.ico'))):
            fetched = fetch(full, tries=2, timeout=30)
            fdata, ctype = fetched
            if fdata is None:
                stats['failed'] += 1
                return m.group(0)
            if full.split('?')[0].lower().endswith('.css') or \
                    (ctype or '').startswith('text/css'):
                css = fdata.decode('utf-8', errors='replace')
                css = inline_css(css, full, cache)
                uri = ('data:text/css;base64,' + base64.b64encode(
                    css.encode()).decode('ascii'))
            else:
                uri = to_data_uri(fdata, ctype, full)
            stats['inlined'] += 1
            return f'{attr}={quote}{uri}{quote}'
        # Plain links: point at archive.org so they work when online.
        return f'{attr}={quote}{full}{quote}'

    html = ATTR_RE.sub(repl, html)
    # Open any clicked links in a new tab rather than inside the iframe.
    if re.search(r'<head[^>]*>', html, re.IGNORECASE):
        html = re.sub(r'(<head[^>]*>)', r'\1<base target="_blank">',
                      html, count=1, flags=re.IGNORECASE)
    else:
        html = '<base target="_blank">' + html

    out = OUT_DIR / f'{name}.html'
    out.write_text(html, encoding='utf-8')
    size_kb = out.stat().st_size / 1024
    print(f'[{name}] done: {size_kb:.0f} KB, '
          f'{stats["inlined"]} assets inlined, '
          f'{stats["failed"]} failed', flush=True)
    return True


def main():
    OUT_DIR.mkdir(exist_ok=True)
    results = {}
    for name, url in SITES.items():
        # Skip sites already cached so reruns only fetch what's missing.
        out = OUT_DIR / f'{name}.html'
        if out.exists() and out.stat().st_size > 10000:
            print(f'[{name}] already cached, skipping', flush=True)
            results[name] = True
            continue
        results[name] = process(name, url)
        time.sleep(20)
    print('\nSummary:')
    for name, ok in results.items():
        print(f'  {name}: {"OK" if ok else "FAILED"}')
    sys.exit(0 if all(results.values()) else 1)


if __name__ == '__main__':
    main()
