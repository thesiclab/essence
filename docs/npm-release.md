# Publish the Essence companion

A maintainer starts the release workflow on `main` for a published stable GitHub release. It checks the exact packed files against the tagged Git tree and installs them in a blank home. A separate job publishes those same bytes. There is no npm token in the repository or workflow.

## First package only

Use a local maintainer session with access to the `@thesiclab` npm scope. [Staging a new package](https://docs.npmjs.com/staged-publishing/) requires Node 22.14 or newer and npm 11.15 or newer. From a clean checkout of the reviewed commit for version 3.7.0, stage a real release candidate in an isolated export. These commands do not change the checkout or publish the final version.

```sh
set -eu
stage_dir=$(mktemp -d)
git archive HEAD | tar -x -C "$stage_dir"
(cd "$stage_dir" && npm pkg set version=3.7.0-rc.0 && npm stage publish --ignore-scripts --access public --tag next)
```

npm creates the package record. The staged candidate is not the public 3.7.0 release. In [the package settings](https://www.npmjs.com/package/@thesiclab/essence/access), add a [trusted publisher](https://docs.npmjs.com/trusted-publishers/): GitHub Actions, organization `thesiclab`, repository `essence`, workflow filename `essence-npm-release.yml`, environment `npm-release`. Allow direct `npm publish`; management of dist-tags is not required. Use the matching GitHub environment with a maintainer approval rule. Create the npm connection when ready to release: npm requires the first successful trusted publication within two days.

Before connecting npm, configure the GitHub `npm-release` environment to allow deployments **only from the branch `main`**, not tags or any other branch, and require independent maintainer approval. Protect `main` and release tags against unauthorized writes, replacement and deletion. The npm trust identity is a workflow name and environment, not a particular Git commit: the external environment branch restriction must not be replaced by a check inside the workflow.

## Release

Publish and verify `@thesiclab/essence@3.7.0` on npm **before creating the `v3.8.0` GitHub release**. The staged prerelease does not count. Complete the registry, provenance and clean-install checks below first.

After the packaging and publishing PRs are merged and their checks pass, create a [GitHub release](https://github.com/thesiclab/essence/releases/new) for the reviewed commit. Use the tag `v` followed by the exact root manifest version. Do not mark the stable release as a prerelease. Run `gh workflow run essence-npm-release.yml -R thesiclab/essence --ref main -f tag=v3.7.0` (substitute the new version for later releases). Approve the `npm-release` job for the run on `main`. No local `npm publish` is needed.

Run the workflow while the release tag is the current tip of protected `main`. The attested workflow commit must be the commit being packed; the workflow refuses an older tag rather than publishing misleading provenance.

After the publish, the run calls [**Attach the npm tarball to an Essence release**](../.github/workflows/essence-release-assets.yml). It downloads `@thesiclab/essence@X.Y.Z` from npm, checks it against npm's `dist.integrity`, and attaches it to the GitHub release as `essence-X.Y.Z.tgz` with `SHA256SUMS`. To attach them to an older release, run it by hand: `gh workflow run essence-release-assets.yml -R thesiclab/essence -f tag=vX.Y.Z`.

For 3.7.0, verify `npm view @thesiclab/essence@3.7.0 version dist.integrity dist.attestations` and the provenance link on the [package page](https://www.npmjs.com/package/@thesiclab/essence). Repeat Trailcam's [reported clean install](https://github.com/thesiclab/trailcam/issues/83) in a disposable home with an empty package cache. Confirm the package exists beside Trailcam and the installer reports no 404. A successful CI run alone is not registry evidence.
