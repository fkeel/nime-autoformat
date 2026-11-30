"""Convert Markdown samples or numbered PCS chair submissions to NIME LaTeX and PDF.

Supported Markdown: standalone ATX headings, paragraphs, and [imageN] tags.
Images may be PDF, PNG or JPEG. Other Markdown syntax is treated as literal text.
Only local image paths within this project are accepted; no network access.
"""
from pathlib import Path
import argparse
import html
import json
import os
import re
from collections import Counter
import shutil
import subprocess
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT / 'mock-submissions'
CHAIR_INPUTS = ROOT / 'chair_submissions'
SAMPLE_INPUTS = ROOT / 'generated_submission'
TEMPLATE = PROJECT / 'templates' / 'music-workshop' / 'nime-music-workshop-template.tex'
OUTPUT = PROJECT / 'build'
FIGURE_REF = re.compile(r'\b(?:fig(?:ure)?|image|photo)\.?\s*#?\s*(\d+)\b', re.I)
CJK = re.compile(r'[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff01-\uff60]+')
SYMBOL = re.compile(r'[\u2460-\u2473\u2588\u2728\U0001f300-\U0001faff]')
CAPTION_LINE = re.compile(r'(?:fig(?:ure)?|image)\.?\s*(\d+)\s*[:.\u2013\u2014-]\s+(.+)', re.I)


def numbered_captions(paragraphs):
    found = {}
    for paragraph in paragraphs:
        for line in paragraph.splitlines():
            match = CAPTION_LINE.fullmatch(line.strip())
            if match and len(line) <= 350:
                found.setdefault(int(match[1]), set()).add(match[2].strip())
    return {n: next(iter(values)) for n, values in found.items() if len(values) == 1}

def escape(text):
    substitutions = {'\\': r'\textbackslash{}', '&': r'\&', '%': r'\%', '$': r'\$',
                     '#': r'\#', '_': r'\_', '{': r'\{', '}': r'\}',
                     '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'}
    literal = ''.join(substitutions.get(c, c) for c in text)
    literal = CJK.sub(lambda m: r'{\NIMECJK ' + m[0] + '}', literal)
    return SYMBOL.sub(lambda m: r'{\NIMESymbol ' + m[0] + '}', literal)

def missing(field):
    return r'\NIMEMissing{' + escape('Missing ' + field) + '}'


def figure_content(path, caption, alt='', number=None, height='0.75', credit=''):
    lines = [r'\centering']
    if path:
        lines.append(r'\includegraphics[width=\linewidth,height=' + height + r'\textheight,keepaspectratio]{images/' + path + '}')
    else:
        lines.append(missing('image' if number is None else f'image {number}'))
    if number is not None:
        lines.append(r'\setcounter{figure}{' + str(number - 1) + '}')
    caption_text = escape(caption) if caption else missing('caption')
    if credit:
        caption_text += r'\enspace ' + escape(credit)
    lines.append(r'\caption{' + caption_text + '}')
    if number is not None:
        lines.append(r'\label{fig:' + str(number) + '}')
    if alt:
        lines.append(r'\Description{' + escape(alt) + '}')
    return lines


def figure(path, caption, alt=''):
    return [r'\begin{figure}[H]', *figure_content(path, caption, alt), r'\end{figure}']


def figure_group(group, lead=False):
    """Keep each group and its captions at its insertion point in the reading order."""
    environment = 'teaserfigure' if lead else 'figure'
    lines = [r'\begin{' + environment + ('}' if lead else '}[H]'), r'\centering']
    pair = len(group) == 2
    side_by_side = pair and group[0]['shape'] == 'portrait'
    for i, item in enumerate(group):
        if i:
            lines.append(r'\hfill' if side_by_side else r'\endgraf\medskip')
        width = r'0.485\linewidth' if side_by_side else r'\linewidth'
        lines.extend([r'\begin{minipage}[t]{' + width + '}', r'\vspace{0pt}'])
        height = '0.34' if pair and not side_by_side else '0.75'
        lines.extend(figure_content(item['path'], item['caption'], item['alt'], item['number'], height))
        lines.append(r'\end{minipage}%')
    return lines + [r'\end{' + environment + '}']


def figure_placement(items, paragraphs):
    """Return the opening group and groups keyed by the preceding paragraph index."""
    if not items:
        return [], {}
    first_citation = {}
    for i, paragraph in enumerate(paragraphs):
        for match in FIGURE_REF.finditer(paragraph):
            first_citation.setdefault(int(match[1]), i)
    groups = []
    for item in items:
        previous = groups[-1][-1] if groups else None
        if (previous and len(groups[-1]) == 1 and item['shape'] in ('portrait', 'panorama')
                and item['shape'] == previous['shape']):
            a, b = first_citation.get(previous['number']), first_citation.get(item['number'])
            if a is None or b is None or abs(a - b) <= 1:
                groups[-1].append(item)
                continue
        groups.append([item])
    first = next((g for g in groups if any(v['path'] for v in g)), None)
    if first:
        groups.remove(first)
    slots = {}
    for i, group in enumerate(groups):
        anchors = [first_citation[v['number']] for v in group if v['number'] in first_citation]
        fallback = max(0, (i + 1) * len(paragraphs) // (len(groups) + 1) - 1)
        slot = min(anchors) if anchors else fallback
        slots.setdefault(slot, []).append(group)
    return first or [], slots


def place_figures(items, paragraphs):
    first, slots = figure_placement(items, paragraphs)
    return (figure_group(first, lead=True) if first else [],
            {i: [line for group in groups for line in figure_group(group)] for i, groups in slots.items()})


def document(title, abstract, lines, authors=(), lead=()):
    preamble, start, _ = TEMPLATE.read_text(encoding='utf-8-sig').partition('\n\\begin{document}')
    if not start:
        raise ValueError(f'Missing document start in {TEMPLATE}')
    # The template's CC notice is sample rights metadata. Review inputs supply no licence.
    contents = title + (abstract or '') + ''.join([*lines, *lead, *authors])
    if CJK.search(contents):
        preamble += '\n' + r'\newfontface\NIMECJK{HaranoAjiMincho-Regular.otf}'
    if SYMBOL.search(contents):
        preamble += '\n' + r'\newfontface\NIMESymbol{seguisym.ttf}'
    # The class capitalizes bylines. Keep the xcolor argument inside a macro.
    preamble += '\n' + r'\DeclareRobustCommand{\NIMEMissing}[1]{\textcolor{red}{\textbf{#1}}}'
    opening = [preamble.rstrip(), r'\setcopyright{none}', r'\authorsaddresses{}',
               r'\setlength{\emergencystretch}{4em}',
               r'\pdfstringdefDisableCommands{\def\NIMECJK{}\def\NIMESymbol{}\def\NIMEMissing#1{#1}}',
               r'\hypersetup{pdftitle={' + escape(title) + '}}', r'\begin{document}',
               r'\title{' + (escape(title) if title else missing('title')) + '}']
    opening.extend(authors or [r'\author{' + missing('author information') + '}'])
    if abstract is not None:
        opening.extend([r'\begin{abstract}', abstract or missing('abstract'), r'\end{abstract}'])
    return '\n'.join(opening + list(lead) + [r'\maketitle'] + lines + [r'\end{document}', ''])


def markdown_document(source, assets):
    body = source.read_text(encoding='utf-8-sig').lstrip('\r\n').splitlines()
    title_heading = re.fullmatch(r'#\s+(.+)', body[0]) if body else None
    title = title_heading[1] if title_heading else ''
    if title_heading:
        body = body[1:]
    abstract = None
    lead = []
    attachments = []
    standalone = source.parent.parent == CHAIR_INPUTS
    if standalone:
        start = next((i for i, s in enumerate(body) if s.strip().lower() == '## abstract'), None)
        if start is None:
            abstract = ''
        else:
            end = next((i for i in range(start + 1, len(body)) if body[i].startswith('## ')), len(body))
            abstract = '\n'.join(escape(s) for s in body[start + 1:end]).strip()
            body = body[:start] + body[end:]
        attachments = sorted(p for p in source.parent.iterdir() if p.is_file() and p != source)
        posters = [p for p in attachments if p.suffix.lower() == '.pdf' and 'poster' in p.stem.lower()]
        if len(posters) == 1:
            assets.mkdir(exist_ok=True)
            shutil.copy2(posters[0], assets / 'poster.pdf')
            # The upload identifies the poster's role but supplies no authored caption.
            lead = figure_group([dict(path='poster.pdf', caption='', alt='Submitted poster',
                                      number=1, shape='other')], lead=True)
    lines = []
    section_commands = ['section', 'subsection', 'subsubsection', 'paragraph', 'subparagraph']
    title_depth = 1 if title_heading else 0
    images = {}
    captions = numbered_captions(body)
    has_picture = False
    if not any(line.strip() for line in body):
        lines.append(missing('description'))
    in_list = False
    for line in body:
        if standalone and line.startswith('- '):
            if not in_list:
                lines.append(r'\begin{itemize}')
                in_list = True
            lines.append(r'\item ' + inline_markdown(line[2:]))
            continue
        if in_list:
            lines.append(r'\end{itemize}')
            in_list = False
        heading = re.fullmatch(r'(#{1,6})\s+(.+)', line)
        picture = re.fullmatch(r'!\[([^\]]*)\]\(([^)]+)\)', line)
        tag = re.fullmatch(r'\[image([1-9][0-9]*)\]', line.strip())
        if tag:
            number = int(tag[1])
            picture = (None, captions.get(number, ''), f'images/image_{number:02d}.jpg')
        if heading:
            depth = max(0, len(heading[1]) - title_depth - 1)
            command = section_commands[min(depth, len(section_commands) - 1)]
            lines.append('\\' + command + '{' + escape(heading[2]) + '}')
        elif picture:
            has_picture = True
            image = (source.parent / picture[2]).resolve()
            if not image.is_relative_to(ROOT):
                raise ValueError(f'Invalid local image: {image}')
            if not image.is_file():
                lines.extend(figure(None, picture[1]))
                continue
            if image.suffix.lower() not in {'.pdf', '.png', '.jpg', '.jpeg'}:
                raise ValueError(f'Unsupported image: {image}')
            if image not in images:
                images[image] = f'image_{len(images) + 1:02d}{image.suffix.lower()}'
            lines.extend(figure(images[image], picture[1]))
        else:
            lines.append(inline_markdown(line) if standalone else escape(line))
    if in_list:
        lines.append(r'\end{itemize}')
    if images:
        assets.mkdir(exist_ok=True)
        for image, name in images.items():
            shutil.copy2(image, assets / name)
    if not has_picture and not lead:
        lines.append(missing('images'))
    if attachments:
        lines += [r'\section{Supplementary Files}', r'\begin{itemize}']
        lines.extend(r'\item ' + escape(p.name) for p in attachments)
        lines.append(r'\end{itemize}')
    return document(title, abstract, lines, lead=lead)


def sample_sources():
    return sorted(SAMPLE_INPUTS.glob('submission */content.md'),
                  key=lambda path: int(path.parent.name.split()[-1]))


def sample_inline(value, available, plain, link):
    result = []
    pos = 0
    for match in re.finditer(r'\b(?:imaginem|image|fig(?:ure)?\.?)\s+(\d+)\b', value, re.I):
        number = int(match[1])
        if number in available:
            result.extend([plain(value[pos:match.start()]), link(number, plain(match[0]))])
            pos = match.end()
    return ''.join(result) + plain(value[pos:])


def sample_layout(source):
    """Resolve the numbered Markdown fixtures once for both export formats."""
    lines = source.read_text(encoding='utf-8-sig').strip().splitlines()
    title = lines.pop(0)[2:].strip() if lines and lines[0].startswith('# ') else ''
    captions = numbered_captions(lines)
    manifest = json.loads((ROOT / 'image_sources.json').read_text(encoding='utf-8-sig'))
    credits = {Path(r['file'].replace('\\', '/')): r.get('author', '') for r in manifest}
    images = {}
    mentions = []
    blocks = []
    fenced = None

    def add(number, path, caption=''):
        path = (source.parent / path).resolve()
        if not path.is_relative_to(source.parent.resolve()):
            raise ValueError(f'Image outside sample: {path}')
        if path.is_file() and path.suffix.lower() not in {'.jpg', '.jpeg', '.png', '.pdf'}:
            raise ValueError(f'Unsupported image: {path}')
        credit = credits.get(path.relative_to(ROOT), '')
        images.setdefault(number, dict(number=number, source=path, path=path.is_file(), alt='',
                                       caption=caption or captions.get(number, ''), shape='other',
                                       credit='Photo by ' + credit if credit else ''))

    for line in lines:
        if line.strip().startswith('```'):
            if fenced is None:
                fenced = []
            else:
                blocks.append(('code', '\n'.join(fenced)))
                fenced = None
        elif fenced is not None:
            fenced.append(line)
        elif match := re.fullmatch(r'\[image([1-9][0-9]*)\]', line.strip()):
            number = int(match[1])
            add(number, f'images/image_{number:02d}.jpg')
            mentions.append((number, len(blocks) - 1))
        elif match := re.fullmatch(r'!\[([^\]]*)\]\((.+)\)', line.strip()):
            number = max(images, default=0) + 1
            add(number, match[2], match[1])
            mentions.append((number, len(blocks) - 1))
        elif match := re.fullmatch(r'(#{1,6})\s+(.+)', line):
            blocks.append((len(match[1]), match[2]))
        elif line.strip():
            blocks.append(('text', line))
    if fenced is not None:
        blocks.append(('code', '\n'.join(fenced)))
    # A photo may be supplied even if its only placeholder is inside a code example.
    for path in sorted((source.parent / 'images').glob('image_*.jpg')):
        match = re.fullmatch(r'image_(\d+)', path.stem)
        if match and int(match[1]) not in images and all(v['source'] != path for v in images.values()):
            number = int(match[1])
            add(number, path)
            mentions.append((number, None))
    lead_number = next((n for n, _ in mentions if images[n]['path']), None)
    slots = {}
    repeated = Counter()
    positions = Counter(slot for _, slot in mentions)
    text_slots = [i for i, (kind, _) in enumerate(blocks) if isinstance(kind, str)]
    for j, (n, slot) in enumerate(mentions):
        repeated[n] += 1
        if n == lead_number and repeated[n] == 1:
            continue
        item = dict(images[n], repeat=repeated[n])
        # Spread a trailing stack of photos through the text. Keep isolated tags
        # and deliberate repeat occurrences at their marked position.
        if text_slots and (slot is None or (slot == len(blocks) - 1 and positions[slot] >= 3 and j < len(mentions) - 1)):
            slot = text_slots[min(len(text_slots) - 1, j * len(text_slots) // len(mentions))]
            while slot + 1 < len(blocks) and blocks[slot][1].startswith('|') and blocks[slot + 1][1].startswith('|'):
                slot += 1
        slots.setdefault(max(0, slot or 0), []).append(item)
    return title, blocks, images.get(lead_number), slots


def sample_pdf(source, assets):
    title, blocks, lead, slots = sample_layout(source)
    available = {item['number'] for group in slots.values() for item in group}
    if lead:
        available.add(lead['number'])
    used_arabic = used_symbols = False

    def text(value):
        nonlocal used_arabic, used_symbols
        parts = []
        for run in re.split(r'([\u0600-\u06ff]+(?: [\u0600-\u06ff]+)*|[\u0370-\u03ff\u2190-\u22ff]+)', value):
            if re.match(r'[\u0600-\u06ff]', run):
                used_arabic = True
                parts.append(r'{\NIMEArabic\beginR ' + escape(run) + r'\endR}')
            elif re.match(r'[\u0370-\u03ff\u2190-\u22ff]', run):
                used_symbols = True
                parts.append(r'{\NIMEMultilingual ' + escape(run) + '}')
            else:
                parts.append(escape(run).replace(r'\_', r'\_\allowbreak{}'))
        return ''.join(parts)

    def sample_figure(item, first=False):
        original = item['source']
        name = None
        n = item['number']
        if item['path']:
            name = f'image_{n:02d}{original.suffix.lower()}'
            assets.mkdir(exist_ok=True)
            shutil.copy2(original, assets / name)
        content = figure_content(name, item['caption'], number=n, height='0.75' if first else '0.35',
                                 credit=item['credit'])
        if item.get('repeat', 1) > 1:
            content.remove(r'\label{fig:' + str(n) + '}')
        env = 'teaserfigure' if first else 'figure'
        return [r'\begin{' + env + ('}' if first else '}[H]'), *content, r'\end{' + env + '}']

    body = []
    commands = ['section', 'section', 'subsection', 'subsubsection', 'paragraph', 'subparagraph']
    for i, (kind, value) in enumerate(blocks or [('text', '')]):
        if isinstance(kind, int):
            body.append('\\' + commands[kind - 1] + '{' + text(value) + '}')
        elif kind == 'code':
            body.append(r'\begin{quote}\ttfamily ' + r'\\{} '.join(text(s) for s in value.splitlines()) + r'\end{quote}')
        else:
            linked = sample_inline(value, available, text,
                                   lambda n, label: rf'\hyperref[fig:{n}]' + '{' + label + '}')
            body.extend([linked or missing('description'), ''])
        for item in slots.get(i, []):
            body.extend(sample_figure(item))
    if not lead and not slots:
        body.append(missing('images'))
    result = document(title, '', body, lead=sample_figure(lead, True) if lead else [])
    fonts = []
    if used_arabic:
        fonts.append(r'\TeXXeTstate=1\newfontface\NIMEArabic[Script=Arabic]{times.ttf}')
    if used_symbols:
        fonts.append(r'\newfontface\NIMEMultilingual{times.ttf}')
    return result.replace(r'\begin{document}', '\n'.join(fonts + [r'\begin{document}', r'\raggedbottom']), 1)


def inline_markdown(text):
    return re.sub(r'\*\*([^*]+)\*\*', lambda m: r'\textbf{' + m[1] + '}', escape(text))


def chair_document(source, assets):
    from PIL import Image, ImageOps

    form = json.loads(source.read_text(encoding='utf-8-sig'))
    uploads = (source.parent / 'uploads').resolve()
    entries = form.get('images') or []
    paragraphs = form.get('description') or []
    if isinstance(paragraphs, str):
        paragraphs = paragraphs.split('\n\n')
    captions = numbered_captions(paragraphs)
    missing_refs = set()
    figures = []
    available = set()
    for number, entry in enumerate(entries, 1):
        original = (uploads / entry.get('file', '')).resolve()
        if not original.is_relative_to(uploads):
            raise ValueError(f'Invalid upload path: {original}')
        name = None
        shape = 'other'
        if original.is_file():
            assets.mkdir(exist_ok=True)
            jpeg = original.suffix.lower() in ('.jpg', '.jpeg')
            name = f'figure_{number:02d}' + ('.jpg' if jpeg else '.png')
            with Image.open(original) as opened:
                oriented = ImageOps.exif_transpose(opened)
                ratio = oriented.width / oriented.height
                if ratio < 1:
                    shape = 'portrait'
                elif ratio >= 2:
                    shape = 'panorama'
                if jpeg:
                    oriented.convert('RGB').save(assets / name, quality=95)
                elif oriented.mode.startswith('I;16') or (oriented.mode == 'I' and opened.format == 'PNG'):
                    # Direct RGBA conversion clips 16-bit samples above 255 to white.
                    oriented.convert('I').point(lambda sample: sample / 257).convert('L').save(assets / name)
                else:
                    oriented.convert('RGBA').save(assets / name)
            available.add(number)
        caption = (entry.get('caption') or '').strip() or captions.get(number, '')
        figures.append(dict(path=name, caption=caption, alt=(entry.get('alt_text') or '').strip(),
                            number=number, shape=shape))

    def linked_text(value):
        if re.search(r'<(?:p|span|br)\b', value, re.I):
            value = html.unescape(re.sub(r'</?(?:p|span|br)\b[^>]*>', '', value, flags=re.I))
        parts = []
        pos = 0
        for match in FIGURE_REF.finditer(value):
            parts.append(escape(value[pos:match.start()]))
            number = int(match[1])
            label = escape(match[0])
            if number in available:
                parts.append(r'\hyperref[fig:' + str(number) + ']{' + label + '}')
            else:
                missing_refs.add(number)
                parts.append(r'\textcolor{red}{' + label + '}')
            pos = match.end()
        return ''.join(parts) + escape(value[pos:])

    abstract = linked_text((form.get('abstract') or '').strip())
    lines = [r'\section{Project Description}']
    if not any(t.strip() for t in paragraphs):
        lines.append(missing('description'))
    lead, placements = place_figures(figures, paragraphs)
    for index, paragraph in enumerate(paragraphs or ['']):
        lines.extend([linked_text(paragraph), ''])
        lines.extend(placements.get(index, []))
    if not figures:
        lines.append(missing('images'))
    lines.append(r'\section{Technical Notes}')
    if form.get('duration'):
        lines.extend(['Duration: ' + linked_text(form['duration']), ''])
    requirements = form.get('technical_requirements') or []
    if requirements:
        lines.extend([r'\begin{itemize}', *[r'\item ' + linked_text(r) for r in requirements], r'\end{itemize}'])
    else:
        lines.append(missing('technical requirements'))
    media = []
    if form.get('video_url'):
        media.append('Video: ' + escape(form['video_url']))
    for field, label in [('audio', 'Audio'), ('video', 'Video'), ('formatted_documents', 'Document')]:
        for attachment in form.get(field) or []:
            details = ' — '.join(filter(None, [attachment.get('file'), attachment.get('description')]))
            media.append(label + ': ' + escape(details))
    if media:
        lines.extend([r'\section{Media and Supplementary Files}', r'\begin{itemize}',
                      *[r'\item ' + item for item in media], r'\end{itemize}'])
    lines.extend([r'\section{Ethical Standards}',
                  linked_text((form.get('ethics_statement') or '').strip()) or missing('ethics statement')])
    if missing_refs:
        numbers = ', '.join(str(n) for n in sorted(missing_refs))
        lines.extend(['', missing('images for figure references ' + numbers)])
    authors = []
    for person in form.get('authors') or []:
        name = escape((person.get('name') or '').strip()) or missing('author name')
        institution = escape((person.get('affiliation') or '').strip()) or missing('affiliation')
        country = escape((person.get('country') or '').strip())
        authors.extend([r'\author{' + name + '}', r'\affiliation{\institution{' + institution +
                        r'}\country{' + country + '}}'])
    return document((form.get('title') or '').strip(), abstract, lines, authors, lead)


def convert(source, output=OUTPUT):
    target = output / 'latex' / source.parent.name / (source.parent.name + '.tex')
    target.parent.mkdir(parents=True, exist_ok=True)
    assets = target.parent / 'images'
    if source.name == 'pcs_form.json':
        try:
            tex = chair_document(source, assets)
        except ModuleNotFoundError as error:
            if error.name != 'PIL':
                raise
            raise SystemExit('PCS image conversion needs Pillow. Use the bundled Python listed in README.md.') from error
    elif source.parent.parent == SAMPLE_INPUTS:
        tex = sample_pdf(source, assets)
    else:
        tex = markdown_document(source, assets)
    for name in ('nimeart.cls', 'ACM-Reference-Format.bst', 'LICENSE'):
        shutil.copy2(TEMPLATE.parent / name, target.parent / name)
    target.write_text(tex, encoding='utf-8')
    return target

def chair_sources():
    for folder in sorted(p for p in CHAIR_INPUTS.iterdir() if p.is_dir()):
        form = folder / 'pcs_form.json'
        if form.is_file():
            yield form
            continue
        candidates = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in ('', '.md')
                      and not p.name.startswith(('.', '_'))]
        if len(candidates) != 1:
            raise ValueError(f'Expected a single Markdown submission in {folder}.')
        yield candidates[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pdf', action='store_true', help='Build PDFs with the installed Tectonic compiler')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--submissions', nargs='+', type=int, help='Numbered Markdown samples; default: all')
    selection.add_argument('--chair-submissions', nargs='+', type=int, help='Numbered PCS chair submissions')
    selection.add_argument('--all-chair-submissions', action='store_true',
                           help='All chair examples, including standalone Markdown submissions')
    parser.add_argument('--output-dir', type=Path, default=OUTPUT, help='Destination for PDFs and LaTeX packages')
    parser.add_argument('--dry-run', action='store_true', help='List selected sources without writing or compiling anything')
    parser.add_argument('--tectonic', default='tectonic', help='Tectonic executable name or path')
    parser.add_argument('--cache', type=Path, help='Use a specific Tectonic package cache')
    parser.add_argument('--font-dir', type=Path,
                        default=Path(os.environ['WINDIR']) / 'Fonts' if 'WINDIR' in os.environ else None,
                        help='Directory containing times.ttf and seguisym.ttf')
    args = parser.parse_args()
    if args.all_chair_submissions:
        sources = list(chair_sources())
    elif args.chair_submissions:
        sources = []
        for number in sorted(set(args.chair_submissions)):
            matches = list(CHAIR_INPUTS.glob(f'{number:02d}_*/pcs_form.json'))
            if len(matches) != 1:
                parser.error(f'Expected one PCS form for chair submission {number}; found {len(matches)}.')
            sources.append(matches[0])
    elif args.submissions:
        numbers = sorted(set(args.submissions))
        if any(number < 1 for number in numbers):
            parser.error('Submission numbers must be positive.')
        sources = [SAMPLE_INPUTS / f'submission {number}' / 'content.md' for number in numbers]
        for source in sources:
            if not source.is_file():
                parser.error(f'Source not found: {source}')
    else:
        sources = sample_sources()
    if not sources:
        raise SystemExit('No source Markdown documents found.')
    if args.dry_run:
        for source in sources:
            print(source.relative_to(ROOT))
        return
    compiler = shutil.which(args.tectonic)
    if args.pdf and not compiler:
        parser.error('Tectonic was not found. Supply --tectonic PATH.')
    if args.pdf and args.font_dir and not args.font_dir.is_dir():
        parser.error(f'Font directory does not exist: {args.font_dir}')
    output = args.output_dir.resolve()
    rendered = output / 'rendered'
    if args.pdf:
        rendered.mkdir(parents=True, exist_ok=True)
    for source in sources:
        target = convert(source, output)
        print(f'{source.relative_to(ROOT)} -> {target}', flush=True)
        if args.pdf:
            environment = os.environ.copy()
            if args.cache:
                args.cache.mkdir(parents=True, exist_ok=True)
                environment['TECTONIC_CACHE_DIR'] = str(args.cache.resolve())
            # A space-free TeX job name keeps hyperref's auxiliary filenames valid on Windows.
            with tempfile.TemporaryDirectory(dir=output) as build, target.open('rb') as tex:
                font_search = ['-Z', f'search-path={args.font_dir.resolve()}'] if args.font_dir else []
                subprocess.run([compiler, '-', '--outdir', build, *font_search],
                               stdin=tex, cwd=target.parent, env=environment, check=True)
                (Path(build) / 'texput.pdf').replace(rendered / target.with_suffix('.pdf').name)

if __name__ == '__main__':
    main()

