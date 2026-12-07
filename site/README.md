# Keep website

This is a static tool page using the Amplifier Smart Tools family theme v0.3.0,
vendored unchanged from `microsoft/amplifier-smart-tools`. The theme is MIT licensed;
its font licenses are included under `site/theme/assets/fonts/`.

Product content lives in `site/site.yaml`, the active logo mark lives in
`site/assets/logo.svg`, and candidate SVG identity explorations live in
`site/identity/`.

## Build and preview locally

From the repository root:

```sh
uv run --no-project --with-requirements site/requirements.txt python site/build.py
python3 -m http.server 8788 --directory _site --bind 127.0.0.1
```

Open `http://127.0.0.1:8788/` for the tool page and `http://127.0.0.1:8788/identity/`
to compare the candidate logo marks. Generated output belongs in ignored `_site/`.

Vendored theme code under `site/theme/` is excluded from this repository's Ruff and
ty checks so it stays an exact upstream copy.

## Publishing

`.github/workflows/website.yml` builds pull requests and `main` pushes, and deploys
`main` to GitHub Pages once Pages is enabled with **GitHub Actions** as the source.
