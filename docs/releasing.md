# Releasing Dirt Disc Studio

Publish only the reviewed release repository. The first release is tagged `v0.1.0`. Its Docker Hub tags are `0.1.0` and `latest`, with architecture-specific tags for the image components.

1. Review the source tree, dependencies, screenshot and proposed GPL-3.0-or-later license. Run the local suites and inspect the native GitHub CI checks.
2. Create public repositories named `dirt-disc-studio` on GitHub and Docker Hub under the approved namespaces. Use the official service login flows. Keep tokens out of Git and use a Docker Hub access token with push rights limited as far as the account supports.
3. Set the non-secret repository variables `DOCKERHUB_USERNAME` and, if different, `DOCKERHUB_NAMESPACE`. Configure the GitHub `release` environment and set its `DOCKERHUB_TOKEN` secret. The unauthenticated verification jobs use the repository variables and do not use the secret. If available, set an environment reviewer. Enable private vulnerability reporting if desired.
4. Configure the Docker Hub description with a link to the corresponding GitHub Releases page before an image is published. Include a link to the source bundle for the version being published.
5. Push the approved tag. Manually run **Publish approved release** and supply the tag. Both native architectures must pass the container and browser suites. The workflow collects exact corresponding source packages from each tested image and publishes them before posting binary images. A missing source package blocks image publication. If an upstream package revision is no longer in the Debian archive, retrieve it from Debian Snapshot or rebuild against a fresh supported base and retest.
6. Verify the public fresh-pull jobs from unauthenticated runners and inspect the final image indexes. Record the published source, release, and image URLs.

Source bundles can be split into numbered parts. Download all parts for the chosen architecture and the SHA-256 file, run `sha256sum -c *.sha256`, then concatenate the sorted parts and extract the resulting gzip-compressed tar. The archives contain Debian source and packaging changes, the Python runtime and package sources, build recipes, and application source. Preserve the bundles with their matching binary tags.
