"""Build every mock submission as editable LaTeX, PDF and offline HTML."""
import argparse
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
PROJECT = SCRIPTS.parent


def build(destination, release, args):
    shared = ['--pdf', '--output-dir', str(destination), '--tectonic', args.tectonic]
    if args.cache:
        shared.extend(['--cache', str(args.cache.resolve())])
    if args.font_dir:
        shared.extend(['--font-dir', str(args.font_dir.resolve())])
    convert = [sys.executable, str(SCRIPTS / 'convert.py'), *shared]
    subprocess.run([*convert, '--all-chair-submissions'], check=True)
    subprocess.run(convert, check=True)
    subprocess.run([sys.executable, str(SCRIPTS / 'build_html.py'), '--ffmpeg', args.ffmpeg,
                    '--output-dir', str(destination / 'rendered' / 'html')], check=True)
    write_build_info(destination, release, args.tectonic, args.ffmpeg)


def write_build_info(destination, release, tectonic, ffmpeg):
    # Hash the working code independently of the checkout's line endings.
    hashes = {p.name: hashlib.sha256(p.read_bytes().replace(b'\r\n', b'\n')).hexdigest()
              for p in sorted(SCRIPTS.iterdir()) if p.suffix in ('.py', '.css', '.json')}
    manifest = {
        'version': release,
        'python': platform.python_version(),
        'python_packages': {name: version(name) for name in ('Pillow', 'pypdfium2')},
        'tectonic': subprocess.check_output([tectonic, '--version'], text=True).splitlines()[0],
        'ffmpeg': subprocess.check_output([ffmpeg, '-version'], text=True).splitlines()[0],
        'script_sha256_lf': hashes,
        'submissions': sorted(p.stem for p in (destination / 'rendered').glob('*.pdf')),
    }
    (destination / 'build-info.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
                                                encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--snapshot', action='store_true', help='Create a new output/VERSION snapshot')
    output.add_argument('--output-dir', type=Path, help='Working output folder (default: build/)')
    parser.add_argument('--tectonic', default='tectonic', help='Tectonic executable name or path')
    parser.add_argument('--ffmpeg', default='ffmpeg', help='FFmpeg executable name or path')
    parser.add_argument('--cache', type=Path, help='Optional Tectonic package cache')
    parser.add_argument('--font-dir', type=Path, help='Directory containing times.ttf and seguisym.ttf')
    args = parser.parse_args()
    release = (PROJECT / 'VERSION').read_text(encoding='utf-8').strip()
    if not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?', release):
        parser.error('VERSION must contain a release identifier such as v0.1.0.')
    snapshots = PROJECT / 'output'
    destination = snapshots / release if args.snapshot else (args.output_dir or PROJECT / 'build').resolve()
    if args.snapshot and destination.exists():
        parser.error(f'{destination} already exists. Run without --snapshot for a working rebuild.')
    if not args.snapshot and (destination.is_relative_to(snapshots) or destination == PROJECT
                              or any(destination.is_relative_to(PROJECT / name)
                                     for name in ('scripts', 'mock-submissions', 'templates'))):
        parser.error('Choose a working output folder outside the repository sources and release snapshots.')
    for name in ('tectonic', 'ffmpeg'):
        path = shutil.which(getattr(args, name))
        if not path:
            parser.error(f'{name} was not found. Supply --{name} PATH.')
        setattr(args, name, str(Path(path).resolve()))
    if args.snapshot:
        snapshots.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.staging-', dir=snapshots) as work:
            staged = Path(work) / 'snapshot'
            build(staged, release, args)
            staged.rename(destination)
    else:
        build(destination, release, args)
    print(destination / 'rendered' / 'html' / 'index.html')


if __name__ == '__main__':
    main()
