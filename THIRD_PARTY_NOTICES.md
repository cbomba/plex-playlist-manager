# Third-party notices and trademarks

Plex Playlist Manager is an independent project. It is **not affiliated with, sponsored by, or endorsed by Plex, Inc., Synology, or the maintainers of Python-PlexAPI**. Names such as Plex, Plex Media Server, Plexamp, and Synology identify compatible products; they remain the property of their respective owners.

## Runtime dependencies

The repository's current WSGI application uses Python 3.9+ standard-library modules, inline HTML/CSS/JavaScript, and Plex HTTP endpoints. It does not bundle the Plex Media Server application, Python-PlexAPI package, Plex artwork/logos, a JavaScript framework, or third-party runtime assets. A separate bundled runtime-license inventory is therefore not currently required.

The Synology operating system, Python runtime, Plex server and web server are supplied and licensed separately by their respective providers. This repository does not redistribute them.

## API reference material

The project consulted the **Python-PlexAPI** playlist implementation to understand Plex HTTP protocol behavior (including playlist creation, move, and item operations). Python-PlexAPI is separately maintained and published under the **BSD 3-Clause License**. Its authors retain the rights to their work. The current application implements its own HTTP client and does not redistribute or require Python-PlexAPI. Protocol interoperability and consultation alone do not automatically require bundling an entire third-party license.

Python-PlexAPI project: https://github.com/pushingkarmaorg/python-plexapi

Python-PlexAPI license: https://github.com/pushingkarmaorg/python-plexapi/blob/master/LICENSE.txt

**Attribution note:** If a future review identifies any copied portions of Python-PlexAPI's implementation (rather than independently implemented protocol calls), add the relevant copyright and full BSD-3-Clause notice to the distributed files before release. Do not remove existing upstream notices.

## Development-only GitHub Actions

CI uses GitHub-maintained and community-used third-party actions referenced by their identifiers in `.github/workflows/tests.yml`, including `actions/checkout` and `actions/setup-python`. These actions execute in GitHub Actions; they are **not distributed as runtime dependencies** by this repository. Consult their respective repositories for notices:

- https://github.com/actions/checkout
- https://github.com/actions/setup-python

## Contributions and future additions

When adding a copied code fragment, third-party dependency, icon, font, image, or other redistributed asset, record its name, source URL, copyright holder, license identifier, and any required full-text license/attribution. Do not assume that online availability permits redistribution. Keep `LICENSE` for project-authored content and preserve third-party notices alongside it.

This is a project-maintenance summary, not a substitute for a legal determination of attribution obligations.
