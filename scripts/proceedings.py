"""Proceedings fields, citations and submitted resource links for offline HTML."""
import json
import re
from functools import lru_cache
from html import escape
from pathlib import Path
from urllib.parse import quote, urlsplit

import pypdfium2 as pdfium


@lru_cache(maxsize=1)
def settings():
    return json.loads(Path(__file__).with_name('proceedings.json').read_text(encoding='utf-8'))


def web_url(value):
    try:
        u = urlsplit(value.strip())
        if u.scheme in ('http', 'https') and u.hostname and not any(c.isspace() for c in value):
            return value.strip()
    except ValueError:
        pass
    return ''


def resources(explicit, paragraphs):
    """Keep submitted URLs local to this entry. Never request a resource to classify it."""
    links = {}
    for item in explicit:
        target = web_url(item['url'] if isinstance(item, dict) else item)
        if target:
            links.setdefault(target, (item.get('label') if isinstance(item, dict) else '') or 'Related resource')
    pattern = r'''(?i)(?<![\w@/])(?:https?://|(?:www\.)?(?:github\.com|gitlab\.com|osf\.io|zenodo\.org|tinyurl\.com)/)[^\s<>"\]]+'''
    for paragraph in paragraphs:
        for m in re.finditer(pattern, paragraph):
            raw = m[0].rstrip('.,;:!?)')
            target = web_url(raw if '://' in raw else 'https://' + raw)
            if not target:
                continue
            host = urlsplit(target).hostname
            context = paragraph[max(0, m.start() - 100):m.start()].casefold()
            if 'calibration data' in context:
                label = 'Calibration data'
            elif 'firmware' in context:
                label = 'Firmware'
            elif 'schematics' in context and 'patches' in context:
                label = 'Source code, schematics and patches'
            elif 'build log' in context:
                label = 'Documentation and build log'
            elif 'prototype' in context:
                label = 'Prototype repository'
            elif host in ('github.com', 'gitlab.com', 'anonymous.4open.science', 'codeberg.org'):
                label = 'Code repository'
            elif host in ('zenodo.org', 'osf.io', 'figshare.com') or re.search(r'\b(dataset|data|source code|repository|documentation)\b', context):
                label = 'Related resource'
            elif 'can be found here' in context:
                label = 'Related link from the description'
            else:
                continue
            links.setdefault(target, label)
    return links


def bib_value(text):
    special = {'\\': r'\textbackslash{}', '{': r'\{', '}': r'\}', '#': r'\#',
               '$': r'\$', '%': r'\%', '&': r'\&', '_': r'\_', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'}
    return ''.join(special.get(c, c) for c in ' '.join(str(text).split()))


def proceedings(pdf, title, authors, track, abstract, paragraphs=(), supplied=()):
    cfg = settings()
    entry = cfg.get('entries', {}).get(pdf.stem, {})
    track = entry.get('track', track)
    editors = entry.get('editor', cfg['editor'])
    doi = str(entry.get('doi', '')).strip()
    public = web_url(entry.get('url', ''))
    pages = str(entry.get('pages', ''))
    article = str(entry.get('articleno', ''))
    count = ''
    local_pdf = '../' + quote(pdf.name)
    if pdf.is_file():
        with pdfium.PdfDocument(pdf) as doc:
            count = str(len(doc))
    links = resources(entry['resources'], ()) if 'resources' in entry else resources(supplied, paragraphs)

    def anchor(href, label):
        return f'<a href="{escape(href)}">{escape(label)}</a>'

    def field(name, html, gap='Not assigned'):
        value = html or f'<span class="missing">{escape(gap)}</span>'
        return f'<div><dt>{escape(name)}</dt><dd>{value}</dd></div>'

    rows = [
        field('Year', escape(cfg['year'])), field('Month', escape(cfg['month'])),
        field('Location', escape(cfg['address'])), field('Track', escape(track), 'Missing track'),
        field('Pages', escape(pages.replace('--', '–'))), field('PDF page count', count, 'Missing PDF'),
        field('Article number', escape(article)), field('Editors', escape(', '.join(editors)), 'Not supplied'),
        field('ISSN', escape(cfg['issn'])),
        field('DOI', anchor('https://doi.org/' + quote(doi, safe='/'), doi) if doi else ''),
        field('PDF link', anchor(local_pdf, 'Open PDF') if count else '', 'Missing PDF'),
        field('Published URL', anchor(public, public) if public else '')]
    if links:
        resource_html = '<ul>' + ''.join(f'<li>{anchor(u, label)} <span class="resource-url">{escape(u)}</span></li>'
                                         for u, label in links.items()) + '</ul>'
    else:
        resource_html = '<p>No link supplied</p>'
    metadata = ('<section id="proceedings"><h2>Proceedings</h2><p>' + escape(cfg['booktitle']) +
                '</p><dl class="publication-fields">' + ''.join(rows) + '</dl>'
                '<h3 id="resources">Data, source code and related resources</h3>' + resource_html + '</section>')
    authors_text = ', '.join(authors)
    citation = '. '.join(escape(s.rstrip('.')) for s in (authors_text, cfg['year'], title, cfg['booktitle'], cfg['address']) if s)
    if pages:
        citation += ', pp. ' + escape(pages.replace('--', '–'))
    citation += '.'
    if doi:
        citation += ' DOI ' + anchor('https://doi.org/' + quote(doi, safe='/'), doi) + '.'
    if count:
        citation += ' ' + anchor(local_pdf, 'PDF')
    fields = {'author': ' and '.join(authors), 'title': title, 'pages': pages.replace('–', '--'), 'numpages': count,
              'booktitle': cfg['booktitle'], 'editor': ' and '.join(editors), 'year': cfg['year'],
              'month': cfg['month'], 'address': cfg['address'], 'issn': cfg['issn'], 'articleno': article,
              'track': track, 'doi': doi, 'url': public, 'abstract': abstract, 'note': 'Mock submission',
              'resources': '; '.join(links)}
    key = re.sub(r'[^a-z0-9]+', '_', pdf.stem.casefold()).strip('_')
    bib = '@inproceedings{nime' + cfg['year'] + '_mock_' + key + ',\n'
    def bib_field(k, v):
        if k in ('url', 'doi', 'resources'):
            value = v.replace('{', '%7B').replace('}', '%7D').replace('\\', '%5C')
        else:
            value = bib_value(v)
        return '  ' + k + ' = {' + value + '}'
    bib += ',\n'.join(bib_field(k, v) for k, v in fields.items()) + '\n}'
    cite = ('<section id="citation"><h2>Citation</h2><p>' + citation + ' <em>Mock submission.</em></p>'
            '<details><summary>BibTeX entry</summary><pre><code>' + escape(bib) + '</code></pre></details></section>')
    return metadata, cite
