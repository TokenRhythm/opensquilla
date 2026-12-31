# OpenSquilla Releases

| Version | Tag | Date | Notes |
|---|---|---|---|
| 0.5.9 | v0.5.9 | 2027-01-01 | Planned: Desktop recovery, more reliable chat, and clearer request failures |
| 0.5.8 | v0.5.8 | 2026-11-05 | Stable: Desktop account sign-in, task-aware routing, and reviewable model recommendations |
| 0.5.7 | v0.5.7 | 2026-10-23 | Stable: document annotations, project Workbench, inline visualizations, and video generation |
| 0.5.6 | v0.5.6 | 2026-09-30 | Stable: core reliability fixes, clearer local file references, and Browser Use (Beta) |
| 0.5.5 | v0.5.5 | 2026-09-23 | Stable: C5 fusion, reliable task continuity, workspace previews, SkillHub, and signed Windows installers |
| 0.5.4 | v0.5.4 | 2026-08-25 | Stable: HTML document editing beta, optional Runtime Packs, per-session routing, resilient C3 fusion, and cross-platform reliability |
| 0.5.3 | v0.5.3 | 2026-08-13 | Maintenance: durable Goals and follow-ups, resilient long-running chats, Skills and schedule workflows, safer recovery, and Web/Desktop refinements |
| 0.5.2 | v0.5.2 | 2026-07-30 | Maintenance: same-turn steering, responsive startup and session history, safer recovery and usage accounting, and Desktop/provider/UI fixes |
| 0.5.1 | v0.5.1 | 2026-07-29 | Maintenance: Full host/Cron reliability, Plan mode and project workspaces, artifact previews, desktop recovery, and provider/UI improvements |
| 0.5.0 | v0.5.0 | 2026-07-23 | Stable: Model Ensemble and multi-provider routing, safer upgrades and profile protection, signed macOS desktop updates, usage reporting, and the OSS download mirror |
| 0.5.0rc4 | v0.5.0rc4 | 2026-07-13 | Preview: safe profile recovery, explicit Windows Portable transfer, Desktop data retention, update reliability, and OSS downloads |
| 0.5.0rc3 | v0.5.0rc3 | 2026-07-10 | Preview: legacy-home migration, provider and routing expansion, desktop/Web UI improvements, runtime hardening, and container images |
| 0.5.0rc2 | v0.5.0rc2 | 2026-07-06 | Preview: provider/router recovery, Web UI upload refresh, desktop/session fixes, and CI contract repair |
| 0.5.0rc1 | v0.5.0rc1 | 2026-07-04 | Preview: Model Ensemble routing, Control UI, managed execution, OpenTUI, and portable retirement |
| 0.4.1 | v0.4.1 | 2026-06-30 | Desktop reliability, six-language client support, telemetry accuracy, router packaging, and mainline governance |
| 0.4.0 | v0.4.0 | 2026-06-27 | Control UI refresh, manual MetaSkills, coding mode, search expansion, and runtime hardening |
| 0.3.0 | v0.3.0 | 2026-05-31 | MetaSkills, Health Doctor, tool compression, and docs release |
| 0.2.1 | v0.2.1 | 2026-05-21 | 0.2 maintenance release |
| 0.2.0 | v0.2.0 | 2026-05-20 | 0.2 release |
| 0.2.0rc1 | v0.2.0rc1 | 2026-05-19 | Second public preview |
| 0.1.0rc1 | v0.1.0rc1 | 2026-05-12 | First public preview |

0.5.x releases (previews and the stable) publish Electron desktop installers,
updater metadata, the versioned Python wheel, and `SHA256SUMS`:

- `OpenSquilla-<version>-mac-arm64.dmg`
- `OpenSquilla-<version>-mac-arm64.zip`
- `OpenSquilla-<version>-win-x64.exe`
- `latest-mac.yml`
- `latest.yml`
- `*.blockmap`
- `opensquilla-<version>-py3-none-any.whl`
- `SHA256SUMS`

0.5.x preview releases are GitHub pre-releases and must not be marked as Latest;
stable releases such as 0.5.9 are normal releases and may be marked Latest
once verified and explicitly confirmed by the maintainer.
They do not publish Windows portable zips, Windows portable latest aliases,
public wheelhouse zips, or separately branded macOS or Linux portable bundles.
The listed macOS `.zip` is the Electron desktop and updater artifact, not a
portable distribution.
Existing 0.4.x release pages keep their legacy Windows portable downloads for
historical compatibility, while new 0.5.x releases publish only the listed
Electron desktop artifacts, updater metadata, versioned wheel, and checksums.

For Windows Desktop upgrades from RC3 to RC4 or later, users must install the
new version directly over the existing installation and must not uninstall RC3
first. The RC3 uninstaller may remove `%APPDATA%\OpenSquilla`; release guidance
must tell users to back up that directory. RC4 and later NSIS packages set
`deleteAppDataOnUninstall=false`.

Container tags follow a separate policy: each release publishes
`ghcr.io/tokenrhythm/opensquilla:<git-tag>`, and Docker `:latest`
tracks the most recently pushed release tag, including previews and backports.
If a backport moves `:latest`, rerun the container workflow from the newest tag
to restore the intended ordering. The fixed release tag is the rollback and
reproducibility contract.

The Windows desktop release workflow must Authenticode sign each new installer
through the approval-gated DigiCert KeyLocker environment. Release notes and
download sections must link to `docs/code-signing-policy.md`. Windows browser
downloads may carry Mark-of-the-Web, and SmartScreen, Smart App Control,
enterprise policy, signer identity, and timestamp verification must be checked
on a real Windows machine before broad promotion. Historical releases retain
their original signing status.

GitHub source archives remain available for code review and developer
reference; source installs should use `git clone` plus Git LFS. Python wheel
filenames must remain versioned because installers validate the version segment
inside the wheel filename.

Release wheels, Electron Desktop installers, and container images include the
CI-built Vue control console; installing those artifacts does not require
Node.js or npm. Git checkouts do not track the generated console. Source
installers and contributors producing Web UI or wheel artifacts require Node.js
22.12+ with npm, run `npm ci` plus `npm run build`, and therefore pay the
frontend dependency download, build-time, and cache-space cost. Backend-only
editable installs remain available without that build. Release notes should
call this out whenever the source build contract changes.

Release docs must describe the unified non-user-initiated network observability
switch. `OPENSQUILLA_PRIVACY_DISABLE_NETWORK_OBSERVABILITY=true` or:

```toml
[privacy]
disable_network_observability = true
```

disables automatic install telemetry, passive update checks, and automatic
desktop update checks at startup and, while the app remains open, at most once
per day. The legacy compatibility environment variables
`OPENSQUILLA_TELEMETRY_DISABLED=true` and
`OPENSQUILLA_UPDATE_CHECK_DISABLED=true` remain honored. Manual user-initiated
update-availability checks do not bypass these controls. Opening a release page
or downloading an asset is a separate user-initiated action and may still
contact GitHub.

Update discovery follows the installed release channel. Stable builds only
offer newer stable releases. Preview builds offer the highest published release
on the same version base — a later RC or the final stable release — and never
jump to a preview on a different base. Supported macOS desktop builds check
after startup and at most once per day while the app remains open; surfaces
without native update support refresh the passive Control UI notice through the
local gateway. These long-running checks are included starting with RC4, so an
already-installed Windows RC3 still requires a manual, in-place RC4 upgrade.

The organization transfer keeps existing v1 update channels compatible with
shipped 0.5.3 and 0.5.4 clients: their `releaseUrl` continues to use the legacy
`https://github.com/opensquilla/opensquilla/releases/tag/<tag>` spelling.
Current clients accept both official repository spellings; new GitHub release
metadata comes from `TokenRhythm/opensquilla`. Keep the legacy v1 field even
when new API and download links use TokenRhythm.

The canonical repository for new release preparation, tags, GitHub Releases,
and GHCR publication is `TokenRhythm/opensquilla`. A checkout may still have
`origin` pointed at the pre-transfer `opensquilla/opensquilla` repository, so
release preparation must verify the canonical remote explicitly and use that
remote for the final tag push. The Aliyun OSS mirror is a separate namespace:
the organization transfer does not change its reviewed bucket, `releases`
prefix, versioned paths, `latest/` aliases, or `channels/` manifests. OSS
promotion remains downstream of the canonical GitHub Release and must preserve
the legacy v1 `releaseUrl` in generated manifests.

Before publishing a final release, run the Draft upgrade audits on macOS and
Windows from every older official baseline in the matrix (0.5.3, 0.5.4,
0.5.7, and 0.5.8). The candidate tag determines which baselines are older.
For example, a 0.5.8 Draft uses the first three, while 0.5.9 uses all four.
Windows covers both default and custom installation paths.
Pre-stage immutable assets for those audits, publish only after they pass, and
advance the moving OSS channels last. An RC must be tested through an in-place
installer replacement: installed stable builds cannot discover a prerelease as
their next automatic update.

README install commands must use tag-pinned URLs such as:

- `https://github.com/TokenRhythm/opensquilla/releases/download/v0.5.9/OpenSquilla-0.5.9-mac-arm64.dmg`
- `https://github.com/TokenRhythm/opensquilla/releases/download/v0.5.9/OpenSquilla-0.5.9-win-x64.exe`
- `https://github.com/TokenRhythm/opensquilla/releases/download/v0.5.9/opensquilla-0.5.9-py3-none-any.whl`

## Release SOP

1. Verify `git status` is clean before starting release prep.
2. Verify that the canonical remote resolves to `TokenRhythm/opensquilla`, fetch
   its `main` branch and tags, and confirm the latest `tokenrhythm/main` SHA is
   the intended release baseline with its required CI run completed successfully.
3. Prepare a release PR from `tokenrhythm/main`: update version metadata,
   `CHANGELOG.md`, `RELEASES.md`, `CONTRIBUTORS.md`, release notes, README
   download sections, install scripts, workflow asset contracts, and release
   tests.
4. Confirm release notes and README download sections link to `PRIVACY.md`,
   `THIRD_PARTY_NOTICES.md`, and `docs/code-signing-policy.md`; do not claim
   Windows code signing before it is enabled. Confirm privacy wording documents
   the unified network observability switch and legacy opt-out environment
   variables.
5. Bump `pyproject.toml`, `uv.lock`, `desktop/electron/package.json`,
   `desktop/electron/package-lock.json`, `install.sh`, and `install.ps1` to the
   release version.
6. Run the focused release contract tests locally, then open and merge the
   release PR only after review and CI pass. Merge only when tagging and
   publication will follow in the same working session: the merged download
   pointers advertise the new version before its assets are public.
7. Fetch `tokenrhythm main --tags`, verify the merged `tokenrhythm/main` SHA and
   CI one more time, then create the annotated tag on that exact SHA and push it
   to the canonical repository:

   ```sh
   git tag -a v0.5.9 <verified-sha> -m "OpenSquilla 0.5.9"
   git push tokenrhythm v0.5.9
   ```

8. Wait for both `.github/workflows/wheelhouse-release.yml` and
   `.github/workflows/docker-image.yml`. Review the draft GitHub Release. For
   the `v0.5.9` stable, confirm it is not marked Pre-release, leave Latest
   unset until the maintainer explicitly confirms it at publish time, and
   confirm it contains only the Electron installers, updater metadata,
   versioned wheel, `SHA256SUMS`, plus GitHub's generated source archives. It
   must not contain `OpenSquilla-*-portable.zip` or
   `OpenSquilla-windows-x64-portable.zip`.
9. Verify GHCR before publishing broadly. For the first container release, make
   the newly created `ghcr.io/tokenrhythm/opensquilla` package public, then
   confirm both `v0.5.9` and `latest` resolve to an amd64/arm64 manifest and
   pass a gateway health smoke test.
10. Publish the GitHub Release only after maintainer confirmation, then verify
   the OSS mirror workflow has consumed the canonical `TokenRhythm/opensquilla`
   release. Check the versioned OSS objects and the promoted aliases/manifests
   before running the post-publish tag URL checks:

   ```sh
   curl --fail --head --location https://github.com/TokenRhythm/opensquilla/releases/download/v0.5.9/OpenSquilla-0.5.9-mac-arm64.dmg
   curl --fail --head --location https://github.com/TokenRhythm/opensquilla/releases/download/v0.5.9/OpenSquilla-0.5.9-win-x64.exe
   curl --fail --head --location https://github.com/TokenRhythm/opensquilla/releases/download/v0.5.9/opensquilla-0.5.9-py3-none-any.whl
   curl --fail --head --location https://github.com/TokenRhythm/opensquilla/releases/download/v0.5.9/SHA256SUMS
   ```

11. If a release tag is wrong before publication, stop and report its peeled
    SHA, the intended SHA, CI result, tag message, and protected-tag ruleset.
    Move it only through the protected-tag repair procedure, restore protection,
    and verify both workflows and the remote peeled tag before continuing.
12. For subsequent previews: bump the package version, docs, workflow
    contracts, and tag to the next preview version, for example `0.5.0rc5` /
    `v0.5.0rc5`. Preview GitHub Releases must remain pre-releases and use
    tag-pinned README URLs until a later stable release is intentionally
    promoted.

## GitHub-only release checks

These checks cannot be fully proven by local artifact generation:

- The tag exists on GitHub and matches `pyproject.toml`.
- The release workflow can fetch hydrated Git LFS router assets.
- The draft GitHub Release title is `OpenSquilla 0.5.9`.
- Preview drafts are marked Pre-release and never Latest; the `v0.5.9`
  stable draft is not marked Pre-release, and Latest is applied only at
  publish after explicit maintainer confirmation.
- Preview GitHub Releases contain the Electron installers, updater metadata,
  versioned wheel, and `SHA256SUMS` after `gh release upload --clobber`.
- Preview GitHub Releases do not contain Windows portable zips or portable
  latest aliases.
- The GHCR package is public, and `v0.5.9` plus `latest` expose both amd64
  and arm64 images that pass the gateway health smoke test.
- After a preview GitHub Release is published, the tag-pinned release asset URLs
  resolve.
- Windows browser downloads may carry Mark-of-the-Web; SmartScreen,
  Smart App Control, enterprise policy, signer identity, and timestamp verification must be
  checked on a real Windows machine.

## Why preview package versions use rc

Release assets are distributed as built artifacts, so the package filename,
installer name, wheel name, and tag should describe the same preview build.
PEP 440 accepts `0.5.0rc4`, while the public GitHub Release title can use the
friendlier name "OpenSquilla 0.5.0 Preview 4".
