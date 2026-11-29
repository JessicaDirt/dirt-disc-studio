# Third-party notices

Dirt Disc Studio application code uses GNU GPL-3.0-or-later. The distribution image contains separately licensed Debian and Python components. The application invokes audio tools as separate executable processes.

| Component | Upstream licensing |
| --- | --- |
| FFmpeg and FFprobe | LGPL/GPL depending on build options. See the Debian package notices and FFmpeg configuration in the corresponding source bundle. |
| SoX and format modules | GPL/LGPL and codec-specific licenses. |
| cdrdao | GPL. |
| xorriso | GPL. |
| CPython | PSF license and incorporated component notices. |
| FastAPI, Uvicorn, Starlette and other Python dependencies | See each installed distribution's license metadata and included license text. Mutagen is GPL-licensed. A wheel's metadata and source govern its terms. |

The image retains Debian package notices under `/usr/share/doc/*/copyright`, Python package license files under `/usr/local/lib/python3.12/site-packages/*.dist-info/`, and the application's license under `/app/LICENSE`. The public release must include matching source archives for both image architectures. Each archive records the exact installed Debian source package names and versions and includes their Debian source files, CPython source, upstream Docker build recipe, Python package source distributions, application source and notices. For published releases, find the archives beside the matching tag on GitHub Releases. The Docker Hub listing should link directly to that release.

The source-build path also fetches Debian and PyPI packages directly from their distributors. Third-party terms still apply to those packages. [FFmpeg licensing](https://ffmpeg.org/legal.html) · [Debian source packages](https://www.debian.org/doc/manuals/debian-faq/pkg-basics.en.html)
