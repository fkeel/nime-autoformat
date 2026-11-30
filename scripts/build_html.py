"""Build the offline HTML collection for the chair submissions and numbered Markdown samples."""
import argparse
import filecmp
import json
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
import zipfile
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

from PIL import Image, ImageOps
from proceedings import proceedings

from convert import (FIGURE_REF, OUTPUT, chair_sources, figure_placement, numbered_captions,
                     sample_inline, sample_layout, sample_sources)


def url(path):
    return quote(str(path).replace('\\', '/'), safe='/')


def missing(field):
    return f'<strong class="missing">Missing {escape(field)}</strong>'


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ('p', 'br', 'div'):
            self.parts.append('\n')


def clean(value):
    value = re.sub(r'<!--.*?-->', '', value, flags=re.S)
    if re.search(r'</?(?:p|br|span|div)\b', value, re.I):
        reader = PlainText()
        reader.feed(value)
        reader.close()
        value = ''.join(reader.parts)
    return value.strip()


INLINE = re.compile(r'https?://[^\s<>"\]]+|\*\*([^*\n]+)\*\*|' + FIGURE_REF.pattern, re.I)


def inline(value, figures=None):
    def replace(match):
        token = match[0]
        if token.startswith('**'):
            return '<strong>' + escape(token[2:-2]) + '</strong>'
        if token.lower().startswith(('https://', 'http://')):
            target = token.rstrip('.,;:!)')
            return f'<a href="{escape(target)}">{escape(target)}</a>' + escape(token[len(target):])
        if figures is None:
            return escape(token)
        number = int(FIGURE_REF.fullmatch(token)[1])
        if number in figures:
            return f'<a href="#figure-{number}">{escape(token)}</a>'
        return f'<span class="missing">{escape(token)} ({missing("image")})</span>'

    text = clean(value)
    parts = []
    start = 0
    for match in INLINE.finditer(text):
        parts.extend([escape(text[start:match.start()]), replace(match)])
        start = match.end()
    return (''.join(parts) + escape(text[start:])).replace('\n', '<br>\n')


def markdown(text, image_numbers=None):
    text = re.sub(r'<!--.*?-->', '', text, flags=re.S).strip()
    text = re.sub(r'\A---\s*\n.*?\n---\s*(?:\n|$)', '', text, count=1, flags=re.S)
    blocks = []
    for block in re.split(r'\n\s*\n', text):
        lines = block.strip().splitlines()
        if not lines:
            continue
        if all(line.startswith('- ') for line in lines):
            blocks.append('<ul>' + ''.join(f'<li>{inline(line[2:])}</li>' for line in lines) + '</ul>')
            continue
        picture = re.fullmatch(r'!\[([^\]]*)\]\((.+)\)', block.strip())
        if picture:
            number = (image_numbers or {}).get(picture[2].removeprefix('./'))
            label = escape(picture[1]) or 'Image'
            blocks.append(f'<p><a href="#figure-{number}">{label}</a></p>' if number else f'<p>{label}</p>')
            continue
        heading = re.fullmatch(r'(#{1,6})\s+(.+)', block.strip())
        if heading:
            level = min(6, max(2, len(heading[1])))
            blocks.append(f'<h{level}>{inline(heading[2])}</h{level}>')
        else:
            blocks.append('<p>' + inline(' '.join(lines)) + '</p>')
    return '\n'.join(blocks)


def manuscript_text(source):
    data = source.read_bytes()
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = data.decode('latin-1')
    return text.replace('\r\n', '\n').replace('\r', '\n')


def docx_text(source):
    ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    with zipfile.ZipFile(source) as archive:
        root = ElementTree.fromstring(archive.read('word/document.xml'))
    lines = []
    for para in root.findall('.//w:body//w:p', ns):
        text = ''.join(node.text or '' for node in para.findall('.//w:t', ns))
        if text.strip():
            lines.append('<p>' + escape(text) + '</p>')
    return '\n'.join(lines)


def section(title, contents, anchor=None):
    ident = f' id="{anchor}"' if anchor else ''
    return f'<section{ident}><h2>{escape(title)}</h2>{contents}</section>'


def wrapper(title, body):
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer"><title>{escape(title)} · NIME 2027</title>
<link rel="stylesheet" href="collection.css"></head><body><main>{body}</main></body></html>
'''


def install(staged, target):
    try:
        if target.is_file() and filecmp.cmp(staged, target, shallow=False):
            return
        for attempt in range(5):
            try:
                staged.replace(target)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(.15 * (2 ** attempt))
    finally:
        staged.unlink(missing_ok=True)


def write_text(path, contents):
    with tempfile.NamedTemporaryFile('w', dir=path.parent, suffix='.tmp', encoding='utf-8',
                                     delete=False) as handle:
        handle.write(contents)
    install(Path(handle.name), path)


class Assets:
    def __init__(self, source, output, ffmpeg):
        self.base = source.resolve()
        self.output = output
        self.relative = Path('media') / source.parent.name if source.name == 'uploads' else Path('media') / source.name
        self.folder = output / self.relative
        self.folder.mkdir(parents=True, exist_ok=True)
        self.ffmpeg = ffmpeg

    def source(self, name):
        if not name or Path(name).name != name:
            raise ValueError(f'Expected an attachment filename in {self.base}: {name!r}')
        path = (self.base / name).resolve()
        if not path.is_relative_to(self.base):
            raise ValueError(f'Attachment is outside its submission: {path}')
        if not path.exists():
            # Some ZIP members store UTF-8 bytes without setting the Unicode flag.
            wanted = unicodedata.normalize('NFC', name)
            matches = []
            for candidate in self.base.iterdir():
                if not candidate.is_file() or not candidate.resolve().is_relative_to(self.base):
                    continue
                names = [candidate.name]
                try:
                    names.append(candidate.name.encode('cp437').decode('utf-8'))
                except UnicodeError:
                    pass
                if any(unicodedata.normalize('NFC', n) == wanted for n in names):
                    matches.append(candidate)
            if len(matches) > 1:
                raise ValueError(f'Ambiguous upload name: {name}')
            if matches:
                return matches[0]
        return path

    def href(self, name):
        return url(self.relative / name)

    def original(self, source, name=None):
        name = name or source.name
        target = self.folder / name
        if not target.is_file() or not filecmp.cmp(source, target, shallow=False):
            with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as handle, source.open('rb') as src:
                shutil.copyfileobj(src, handle)
            install(Path(handle.name), target)
        return self.href(name)

    def preview(self, name, encode):
        relative = Path('previews') / name
        target = self.folder / relative
        target.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as work:
            staging = Path(work) / name
            encode(staging)
            install(staging, target)
        return self.href(relative)

    def transcode(self, source, suffix, options):
        if not self.ffmpeg:
            raise ValueError(f'FFmpeg is required for {source.name}. Provide --ffmpeg PATH.')

        def encode(target):
            subprocess.run([self.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-i',
                            str(source), *options, str(target)], check=True)
        return self.preview(source.name + suffix, encode)


def figure_info(assets, entry, number, captions):
    src = assets.source(entry['file'])
    item = dict(number=number, caption=(entry.get('caption') or '').strip() or captions.get(number, ''),
                alt=entry.get('alt_text') or '', credit=entry.get('credit') or '',
                shape='other', path='', original='')
    if not src.is_file():
        return item
    item['original'] = assets.original(src, entry['file'])
    with Image.open(src) as image:
        oriented = ImageOps.exif_transpose(image)
        ratio = oriented.width / oriented.height
        item['shape'] = 'portrait' if ratio < 1 else 'panorama' if ratio >= 2 else 'other'
        if image.format in ('GIF', 'WEBP') or (image.format in ('JPEG', 'PNG') and
                image.mode in ('RGB', 'RGBA', 'L', 'LA', 'P') and image.getexif().get(274, 1) == 1):
            item['path'] = item['original']
        else:
            if oriented.mode.startswith('I;16') or (oriented.mode == 'I' and image.format == 'PNG'):
                ready = oriented.convert('I').point(lambda sample: sample / 257).convert('L')
            else:
                ready = oriented.convert('RGBA')
            item['path'] = assets.preview(f'figure-{number}.png', ready.save)
    return item


def figures_html(group):
    if not group:
        return ''
    layout = ' pair' if len(group) == 2 and group[0]['shape'] == 'portrait' else ''
    pieces = [f'<div class="figures{layout}">']
    for fig in group:
        n = fig['number']
        caption = escape(fig['caption']) if fig['caption'] else missing('caption')
        content = missing(f'image {n}')
        if fig['path']:
            alt = escape(fig['alt'] or fig['caption'] or f'Figure {n}')
            content = f'<a href="{fig["original"]}"><img alt="{alt}" src="{fig["path"]}"></a>'
        credit = f'<span class="credit">{escape(fig["credit"])}</span>' if fig['credit'] else ''
        anchor = f'figure-{n}' if fig.get('repeat', 1) == 1 else f'figure-{n}-repeat-{fig["repeat"]}'
        pieces.append(f'<figure class="{fig["shape"]}" id="{anchor}">{content}'
                      f'<figcaption><b>Figure {n}.</b> {caption}{credit}</figcaption></figure>')
    return ''.join(pieces) + '</div>'


def media_section(assets, entries, kind):
    clips = []
    for entry in entries:
        name = entry['file']
        src = assets.source(name)
        if not src.is_file():
            clips.append(f'<p>{missing(kind)} · {escape(name)}</p>')
            continue
        original = player = assets.original(src, name)
        detail = entry.get('description', '')
        if kind == 'audio' and src.suffix.lower() == '.wav':
            # Native players vary in support for float PCM and multichannel WAV.
            # Preserve the original channel mix and resolution in the download.
            if '16-bit PCM' not in entry.get('format', '') or not re.search(r'\b[12] ch\b', entry.get('format', '')):
                player = assets.transcode(src, '.mp3', ['-vn', '-ac', '2', '-ar', '48000', '-c:a', 'libmp3lame', '-q:a', '2'])
                if re.search(r'\b(?:[3-9]|\d{2,}) ch\b', entry.get('format', '')):
                    detail = ' · '.join(filter(None, [detail, 'Stereo listening copy']))
        if kind == 'video' and src.suffix.lower() == '.mov':
            player = assets.transcode(src, '.mp4', ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '21',
                                                   '-c:a', 'aac', '-movflags', '+faststart'])
        options = ' playsinline' if kind == 'video' else ''
        label = escape(detail or name)
        fmt = ' · '.join(str(entry[k]) for k in ('format', 'resolution', 'codec') if entry.get(k))
        clips.append(f'<div class="clip"><p><b>{label}</b></p><{kind} controls preload="none"{options} '
                     f'aria-label="{label}" src="{player}"></{kind}><p class="file">'
                     f'<a href="{original}" download>{escape(name)}</a> {escape(fmt)}</p></div>')
    return section(kind.title(), ''.join(clips), kind) if clips else ''


def documents(assets, entries, image_numbers):
    items = []
    for entry in entries:
        src = assets.source(entry['file'])
        if not src.is_file():
            items.append(f'<p>{missing("document")} · {escape(src.name)}</p>')
            continue
        href = assets.original(src, entry['file'])
        ext = src.suffix.lower()
        if ext == '.pdf':
            preview = f'<object type="application/pdf" data="{href}" aria-label="{escape(src.name)}"><a href="{href}">Open PDF</a></object>'
        elif ext == '.docx':
            preview = docx_text(src)
        elif ext == '.md':
            preview = markdown(manuscript_text(src), image_numbers)
        else:
            preview = ''
        link = f'<a href="{href}" download>Download {escape(src.name)}</a>'
        if preview:
            items.append(f'<details><summary>{escape(src.name)}</summary>{link}{preview}</details>')
        else:
            items.append(f'<p>{link}</p>')
    return section('Submitted documents', ''.join(items), 'documents') if items else ''


def header(title, track, byline, nav, pdf):
    nav = [('abstract', 'Abstract'), ('proceedings', 'Proceedings'), ('resources', 'Data and code'),
           *nav, ('citation', 'Citation')]
    nav = [f'<a href="#{anchor}">{label}</a>' for anchor, label in nav]
    if pdf.is_file():
        nav.append(f'<a href="../{url(pdf.name)}">Formatted PDF</a>')
    return (f'<header><a class="back" href="index.html">← All submissions</a><p class="track">Mock submission · {escape(track)}</p>'
            f'<h1>{escape(title) if title else missing("title")}</h1>{byline}'
            '<nav aria-label="Submission contents">' + ''.join(nav) + '</nav></header>')


def pcs_page(source, output, ffmpeg):
    form = json.loads(source.read_text(encoding='utf-8-sig'))
    assets = Assets(source.parent / 'uploads', output, ffmpeg)
    paragraphs = form.get('description') or []
    if isinstance(paragraphs, str):
        paragraphs = paragraphs.split('\n\n')
    paragraphs = [clean(p) for p in paragraphs if clean(p)]
    captions = numbered_captions(paragraphs)
    entries = form.get('images') or []
    figures = [figure_info(assets, e, n, captions) for n, e in enumerate(entries, 1)]
    known = {f['number'] for f in figures if f['path']}
    first, placements = figure_placement(figures, paragraphs)
    abstract = inline(form.get('abstract') or '', known) or missing('abstract')
    article = []
    for i, paragraph in enumerate(paragraphs or ['']):
        article.append('<p>' + (inline(paragraph, known) if paragraph else missing('description')) + '</p>')
        article.extend(figures_html(g) for g in placements.get(i, []))
    if not figures:
        article.insert(0, missing('images'))
    authors = []
    for person in form.get('authors') or []:
        name = escape(person.get('name') or '') or missing('author name')
        institution = escape(person.get('affiliation') or '') or missing('affiliation')
        country = escape(person.get('country') or '')
        authors.append(f'<li><b>{name}</b><small>{", ".join(filter(None, [institution, country]))}</small></li>')
    byline = '<ul class="byline">' + ''.join(authors) + '</ul>' if authors else missing('author information')
    requirements = form.get('technical_requirements') or []
    tech = ('<p>' + inline(form['duration']) + '</p>') if form.get('duration') else ''
    tech += ('<ul>' + ''.join('<li>' + inline(v, known) + '</li>' for v in requirements) + '</ul>'
             if requirements else missing('technical requirements'))
    audio_entries = form.get('audio') or []
    video_entries = form.get('video') or []
    docs = form.get('formatted_documents') or []
    audio = media_section(assets, audio_entries, 'audio')
    video = media_section(assets, video_entries, 'video')
    external = (form.get('video_url') or '').strip()
    if urlsplit(external).scheme.lower() in ('http', 'https'):
        link = f'<p><a href="{escape(external)}">External video · {escape(urlsplit(external).hostname or external)}</a></p>'
        video = video.removesuffix('</section>') + link + '</section>' if video else section('Video', link, 'video')
    nav = [(key, label) for key, label, show in [('audio', 'Audio', audio), ('video', 'Video', video),
           ('description', 'Description', True), ('documents', 'Documents', docs)] if show]
    title, track = form.get('title') or '', form.get('track') or ''
    pdf = output.parent / (source.parent.name + '.pdf')
    names = [person['name'].strip() for person in form.get('authors') or [] if (person.get('name') or '').strip()]
    raw_abstract = clean(form.get('abstract') or '')
    metadata, cite = proceedings(pdf, title, names, track, raw_abstract,
                                 [raw_abstract, *paragraphs, *requirements], form.get('resources') or [])
    body = [header(title, track, byline, nav, pdf),
            section('Abstract', '<p>' + abstract + '</p>', 'abstract'), figures_html(first), metadata, audio, video,
            section('Project description', ''.join(article), 'description'), section('Technical requirements', tech)]
    if form.get('bios'):
        body.append(section('Artist biographies', ''.join('<p>' + inline(b) + '</p>' for b in form['bios'])))
    body.append(section('Ethical standards', '<p>' + (inline(form.get('ethics_statement') or '', known)
                                                     or missing('ethics statement')) + '</p>'))
    body.append(documents(assets, docs, {e['file']: n for n, e in enumerate(entries, 1) if n in known}))
    body.append(cite)
    return title, track, ''.join(body), len(audio_entries), len(video_entries)


def standalone_page(source, output, ffmpeg):
    import pypdfium2 as pdfium

    assets = Assets(source.parent, output, ffmpeg)
    title_line, _, manuscript = manuscript_text(source).strip().partition('\n')
    title = title_line.removeprefix('# ').strip() if title_line.startswith('# ') else ''
    if not title:
        manuscript = title_line + '\n' + manuscript
    track_match = re.search(r'^\*\*Track:\*\*\s*(.+)$', manuscript, re.M)
    track = track_match[1].strip() if track_match else ''
    if track_match:
        manuscript = manuscript[:track_match.start()] + manuscript[track_match.end():]
    files = [p for p in sorted(source.parent.iterdir()) if p.is_file() and p != source and not p.name.startswith(('.', '_'))]
    videos = [p for p in files if p.suffix.lower() in ('.mp4', '.webm', '.mov')]
    audios = [p for p in files if p.suffix.lower() in ('.mp3', '.wav', '.ogg', '.m4a')]
    posters = [p for p in files if p.suffix.lower() == '.pdf' and 'poster' in p.stem.lower()]
    nav = [(key, label) for key, label, show in [('audio', 'Audio', audios), ('video', 'Video', videos),
           ('submission', 'Submission text', True), ('documents', 'Documents', True)] if show]
    pdf = output.parent / (source.parent.name + '.pdf')
    abstract_match = re.search(r'^##\s+Abstract\s*\n(.*?)(?=^#{1,2}\s|\Z)', manuscript, re.M | re.S | re.I)
    abstract = abstract_match[1].strip() if abstract_match else ''
    if abstract_match:
        manuscript = manuscript[:abstract_match.start()] + manuscript[abstract_match.end():]
    metadata, cite = proceedings(pdf, title, [], track.removeprefix('NIME 2027 — '), abstract,
                                 [abstract, *manuscript.splitlines()])
    body = [header(title, track, missing('author information'), nav, pdf),
            section('Abstract', markdown(abstract) if abstract else missing('abstract'), 'abstract')]
    if posters:
        for i, poster in enumerate(posters, 1):
            href = assets.original(poster)
            with pdfium.PdfDocument(poster) as doc:
                page = doc[0]
                image = page.render(scale=1.6).to_pil()
                preview = assets.preview(f'poster-{i}.png', image.save)
            body.append(figures_html([dict(number=i, path=preview, original=href, caption='', credit='',
                                           alt='Submitted poster for ' + title, shape='other')]))
    else:
        body.append(missing('images'))
    body.extend([metadata, media_section(assets, [{'file': p.name} for p in audios], 'audio'),
                 media_section(assets, [{'file': p.name} for p in videos], 'video'),
                 '<article id="submission">' + markdown(manuscript) + '</article>'])
    attachments = [{'file': p.name} for p in files if p not in videos and p not in audios]
    body.append(documents(assets, attachments + [{'file': source.name}], {}))
    body.append(cite)
    return title, track, ''.join(body), len(audios), len(videos)


def sample_page(source, output):
    title, blocks, lead, slots = sample_layout(source)
    assets = Assets(source.parent, output, None)
    pictures = {}
    available = {item['number'] for group in slots.values() for item in group}
    if lead:
        available.add(lead['number'])

    def picture(item):
        src = item['source']
        if src not in pictures:
            original = ''
            if item['path']:
                original = assets.original(src, f'image_{item["number"]:02d}{src.suffix.lower()}')
            display = original
            if original and src.suffix.lower() == '.pdf':
                import pypdfium2 as pdfium
                with pdfium.PdfDocument(src) as doc:
                    image = doc[0].render(scale=1.6).to_pil()
                    display = assets.preview(f'image-{item["number"]}.png', image.save)
            pictures[src] = original, display
        original, display = pictures[src]
        return figures_html([dict(item, path=display, original=original)])

    label = source.parent.name.capitalize()
    pdf = output.parent / (source.parent.name + '.pdf')
    metadata, cite = proceedings(pdf, title, [], '', '', [value for kind, value in blocks if kind == 'text'])
    body = [header(title, label, missing('author information'), [], pdf),
            section('Abstract', '<p>' + missing('abstract') + '</p>', 'abstract')]
    if lead:
        body.append(picture(lead))
    body.append(metadata)
    if not lead and not slots:
        body.append(missing('images'))
    for i, (kind, value) in enumerate(blocks or [('text', '')]):
        if isinstance(kind, int):
            level = max(2, kind)
            body.append(f'<h{level}>{escape(value)}</h{level}>')
        elif kind == 'code':
            body.append('<pre><code>' + escape(value) + '</code></pre>')
        else:
            linked = sample_inline(value, available, inline, lambda n, label: f'<a href="#figure-{n}">{label}</a>')
            body.append('<p>' + (linked or missing('description')) + '</p>')
        body.extend(picture(item) for item in slots.get(i, []))
    body.append(cite)
    return title, ''.join(body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ffmpeg', default=shutil.which('ffmpeg'), help='FFmpeg with libmp3lame, libx264 and AAC')
    parser.add_argument('--output-dir', type=Path, default=OUTPUT / 'rendered' / 'html', help='Collection folder beside the generated PDFs')
    args = parser.parse_args()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    write_text(output / 'collection.css', Path(__file__).with_name('collection.css').read_text(encoding='utf-8'))
    groups = {}
    for source in chair_sources():
        render = pcs_page if source.name == 'pcs_form.json' else standalone_page
        title, track, body, naudio, nvideo = render(source, output, args.ffmpeg)
        filename = source.parent.name + '.html'
        write_text(output / filename, wrapper(title or 'Untitled submission', body))
        media = [f'{n} {word}' for n, word in [(naudio, 'audio clip' if naudio == 1 else 'audio clips'),
                                               (nvideo, 'video' if nvideo == 1 else 'videos')] if n]
        details = f'<small>{" · ".join(media)}</small>' if media else ''
        groups.setdefault(track.removeprefix('NIME 2027 — '), []).append(
            f'<li><a href="{url(filename)}">{escape(title) or missing("title")}</a>{details}</li>')
        print(filename, flush=True)
    samples = []
    for source in sample_sources():
        title, body = sample_page(source, output)
        filename = source.parent.name + '.html'
        write_text(output / filename, wrapper(title or source.parent.name, body))
        samples.append(f'<li><a href="{url(filename)}">{escape(title) or missing("title")}</a></li>')
        print(filename, flush=True)
    index = ('<header><p class="track">NIME 2027</p><h1>Submission examples</h1>'
             '<nav aria-label="Collections"><a href="#chair">Chair submissions</a>'
             '<a href="#samples">Numbered Markdown samples</a></nav></header><div id="chair">')
    for track, rows in groups.items():
        index += section(track, '<ol class="catalog">' + ''.join(rows) + '</ol>')
    index += '</div>' + section('Numbered Markdown samples', '<ol class="catalog">' + ''.join(samples) + '</ol>', 'samples')
    write_text(output / 'index.html', wrapper('Submission examples', index))


if __name__ == '__main__':
    main()
