#!/usr/bin/env python3
'''Inline a wget --page-requisites mirror into one standalone HTML file.

Usage: inline_wget.py <mirror_dir> <output_html>

Finds the main archived page inside the mirror directory, then replaces
every local src/href reference (including url(...) inside downloaded
CSS) with a data URI, producing a single offline-ready file.
'''
import base64
import mimetypes
import re
import sys
from pathlib import Path
from urllib.parse import unquote

ATTR_RE = re.compile(
    r'''(src|href|background)\s*=\s*(["'])(.*?)\2''',
    re.IGNORECASE | re.DOTALL)
CSS_URL_RE = re.compile(r'url\(\s*["\']?([^"\')]+)["\']?\s*\)')


def find_main_html(root):
    '''The page itself lives under the if_ snapshot directory.'''
    candidates = sorted(
        root.rglob('*.html'),
        key=lambda p: (0 if 'if_' in str(p) else 1, len(str(p))),
    )
    if not candidates:
        raise SystemExit(f'no html files found under {root}')
    return candidates[0]


def to_data_uri(path):
    ctype = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    b64 = base64.b64encode(path.read_bytes()).decode('ascii')
    return f'data:{ctype};base64,{b64}'


def resolve_local(ref, base_dir, mirror_root=None):
    ref = unquote(ref.split('?')[0].split('#')[0])
    if not ref or ref.startswith(('data:', 'mailto:', 'javascript:')):
        return None
    # Wayback-rewritten refs are absolute: map them onto the mirror
    # tree, where wget collapses '://' into ':/'.
    archived = None
    if ref.startswith('//web.archive.org/'):
        archived = ref[len('//web.archive.org/'):]
    elif ref.startswith(('http://web.archive.org/',
                         'https://web.archive.org/')):
        archived = ref.split('web.archive.org/', 1)[1]
    elif ref.startswith('/web/'):
        archived = ref[1:]
    if archived is not None:
        if mirror_root is None:
            return None
        local = archived.replace('http://', 'http:/') \
                        .replace('https://', 'https:/')
        p = (mirror_root / 'web.archive.org' / local).resolve()
        if not p.is_file():
            # wget --adjust-extension may have added .html
            alt = p.with_name(p.name + '.html')
            p = alt if alt.is_file() else p
        return p if p.is_file() else None
    if ref.startswith(('http:', 'https:', '//')):
        return None
    p = (base_dir / ref).resolve()
    return p if p.is_file() else None


def inline_css_text(css, css_dir, mirror_root):
    def repl(m):
        p = resolve_local(m.group(1), css_dir, mirror_root)
        return f'url({to_data_uri(p)})' if p else m.group(0)
    return CSS_URL_RE.sub(repl, css)


def main():
    mirror_dir = Path(sys.argv[1])
    out_path = Path(sys.argv[2])
    main_html = find_main_html(mirror_dir)
    base_dir = main_html.parent
    html = main_html.read_text(encoding='utf-8', errors='replace')
    stats = {'inlined': 0, 'left': 0}

    def repl(m):
        attr, quote, raw = m.group(1), m.group(2), m.group(3)
        p = resolve_local(raw, base_dir, mirror_dir)
        if p is None or p.suffix.lower() in ('.html', '.htm'):
            stats['left'] += 1
            # Make Wayback nav links absolute so they work when clicked.
            if raw.startswith('/web/'):
                return (f'{attr}={quote}https://web.archive.org'
                        f'{raw}{quote}')
            return m.group(0)
        if p.suffix.lower() == '.css':
            css = inline_css_text(
                p.read_text(encoding='utf-8', errors='replace'),
                p.parent, mirror_dir)
            uri = ('data:text/css;base64,' +
                   base64.b64encode(css.encode()).decode('ascii'))
        else:
            uri = to_data_uri(p)
        stats['inlined'] += 1
        return f'{attr}={quote}{uri}{quote}'

    html = ATTR_RE.sub(repl, html)
    if re.search(r'<head[^>]*>', html, re.IGNORECASE):
        html = re.sub(r'(<head[^>]*>)', r'\1<base target="_blank">',
                      html, count=1, flags=re.IGNORECASE)
    else:
        html = '<base target="_blank">' + html

    out_path.write_text(html, encoding='utf-8')
    print(f'{out_path.name}: {out_path.stat().st_size // 1024} KB, '
          f'{stats["inlined"]} assets inlined, {stats["left"]} refs left')


if __name__ == '__main__':
    main()
