# Contributing

Use generated audio fixtures for issues, tests and screenshots. Keep private paths, credentials, personal libraries and copied artwork out of commits. Tell us your Dirt Disc Studio version, architecture, source format and expected result. If you can reproduce an issue with generated audio, include the shortest steps that trigger it.

Use Python 3.12, FFmpeg, FFprobe, SoX with its audio plugins, cdrdao, xorriso, isoinfo and libcue for local development.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-test.txt
python -m unittest -v
```

See [the test instructions](docs/testing.md) for the Docker and browser suites. Keep changes focused and include a test for behavior changes. By submitting a contribution, you agree to license it under the project's GNU GPL-3.0-or-later license.

For a security issue, follow [SECURITY.md](SECURITY.md).
