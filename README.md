# NIME Autoformat

Convert NIME mock submissions into editable LaTeX, formatted PDFs and offline HTML pages with audio, video and supporting documents.

## AI Usage
Except for this message, all code as well as the readme are generated using Codex GPT-6.2 Astra


**[Browse all 36 rendered examples](output/v0.1.0/rendered/html/index.html) · [Open the PDFs](output/v0.1.0/rendered/) · [Open the editable LaTeX](output/v0.1.0/latex/)**

Download or clone the repository and open the HTML index in a browser. Each submission page links to its PDF. The local media players work offline. External video links need an internet connection.

## What is included

| Folder | Contents |
| --- | --- |
| [mock-submissions/chair_submissions](mock-submissions/chair_submissions/) | 20 PCS test forms with uploads and test notes, plus the standalone *People’s Oscillator* manuscript, poster and video |
| [mock-submissions/generated_submission](mock-submissions/generated_submission/) | 15 numbered Markdown samples with 60 photographs and deliberate formatting edge cases |
| [scripts](scripts/) | The full build command, PDF and HTML converters, and HTML stylesheet |
| [templates/music-workshop](templates/music-workshop/) | The NIME Music and Workshop template, class and supplied supporting files |
| [output/v0.1.0](output/v0.1.0/) | A snapshot built with converter version `v0.1.0`. Each submission has an editable package in `latex/`, a PDF in `rendered/` and an HTML page in `rendered/html/` |

## Rebuild locally

Use Python 3.12 with the dependencies in [requirements.txt](requirements.txt), Tectonic and FFmpeg. FFmpeg needs H.264, AAC and MP3 encoding through `libx264`, `aac` and `libmp3lame`. The full Unicode test set also uses `times.ttf` and `seguisym.ttf`. The converter finds them in the Windows Fonts folder. On another system, supply a directory containing those fonts with `--font-dir`. The first PDF build may download TeX packages into Tectonic’s cache.

From the repository root, run the following commands in your Python environment.

```sh
python -m pip install -r requirements.txt
python scripts/build.py
```

Open `build/rendered/html/index.html` when the build finishes. The PDFs are in `build/rendered/` and the editable sources are in `build/latex/`. Each LaTeX package includes its figures, document class and bibliography style.

The build looks for `tectonic` and `ffmpeg` on PATH. Use `--tectonic PATH` or `--ffmpeg PATH` to select specific executables, and `--cache PATH` to reuse a Tectonic cache. Paths containing spaces need quotes.

### Build one PDF

```sh
python scripts/convert.py --pdf --chair-submissions 3
python scripts/convert.py --pdf --submissions 15
```

The first command builds *Errors (Manual Social)* from its PCS form. The second builds the numbered Markdown sample with the missing fifth image. Add `--dry-run` to list the selected source. To refresh the entire HTML collection after building PDFs, run `python scripts/build_html.py`.

### Save a new version

Set [VERSION](VERSION) to the new release identifier, for example `v0.2.0`, then run the snapshot command.

```sh
python scripts/build.py --snapshot
```

The completed build goes in `output/v0.2.0/`. An existing version is preserved. Use `python scripts/build.py` for repeated working builds. Each snapshot includes a [build record](output/v0.1.0/build-info.json) with the converter version, tool versions, script hashes and submission list. When committing a release, use the same identifier for the Git tag so readers can retrieve its source revision.

## Reading the test results

The PCS examples use the named author roster in each form. Their [test manifest](mock-submissions/chair_submissions/manifest.csv) and per-submission notes identify deliberate anonymity tests in filenames, text and document metadata. Missing bylines, abstracts, figures and captions appear in red. Photographer credits come from the [image-source manifest](mock-submissions/image_sources.json). The 15 numbered manuscripts supply no author bylines or captions. The Markdown converter supports headings, fenced code and image tags. Some list and table syntax in the stress tests appears as literal text.

The HTML pages retain original media downloads alongside playback copies where needed. This includes a stereo listening copy of the eight-channel WAV and an H.264 copy of the ProRes video. Keep each version’s entire `rendered/` folder together when copying the results.

## Proceedings metadata and resource links

Each entry opens with its abstract and first figure. The proceedings section gives the year, month, location, track, editors, ISSN, page range, PDF page count, article number, DOI, published URL and local PDF link. The citation and BibTeX entry use the same metadata. The PDF page count comes from the rendered file. Official page ranges, article numbers, editors and identifiers stay visibly unassigned until supplied. [Reference proceedings entry](https://nime.org/proc/nime2026_1/index.html)

Edit [proceedings.json](scripts/proceedings.json) to set conference-wide metadata. Under `entries`, use the submission folder name as the key. An entry can set `pages`, `articleno`, `doi`, `url`, `track`, `editor` or `resources`. Supply editors as an array of names.

The **Data, source code and related resources** field accepts multiple labeled links. The converter also recognizes repository, firmware, documentation and dataset URLs in submission text. It reproduces submitted URLs without contacting them. To specify exactly which links appear, add a `resources` array to the entry, as in this example.

```json
{
  "03_errors-manual-social": {
    "resources": [
      {
        "label": "Firmware",
        "url": "https://github.com/delapruebalab/errors-manual-social-firmware"
      }
    ]
  }
}
```

## Source material

Template files retain the upstream notices and [included license](templates/music-workshop/LICENSE). Photo credits and source links are recorded per file. *The People’s Oscillator* includes the supplied BBC Ideas video *Populism explained*. Its submission folder contains no redistribution permission for that clip. [Upstream NIME template](https://github.com/NIME-conference/nime-template)
