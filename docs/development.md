# Development

## GNOME control tool

When `wayland-vnc-grd` is installed, provisioning and password changes prefer
`/opt/wayland-vnc/grd/bin/grdctl`. A distribution's `/usr/bin/grdctl` may be RDP-only
even while our private daemon serves VNC. Fall back to the distribution tool only
when the private executable is unavailable. The runtime tests cover both choices.

The hardware-validation runner passes its disposable viewer password to the
connection-file helper over stdin, never through process arguments.

The container Markdown linter scans all owned documents, including new untracked
files. Generated `.venv` dependency licenses are excluded alongside vendor and
artifact directories; their upstream formatting is not a project lint defect.

The packages install a working product: a hardened systemd **user** unit that runs
WayVNC inside the logged-in Wayland session, enabled and started at install, with a
random viewer password generated on first start. `serve` fails closed on anything but
a native Wayland session and on a backend the capability probe did not select.

What is *not* settled is qualification. `doctor` collects capabilities and names a
backend candidate, and a candidate is not a supported configuration: no desktop is
release-qualified until it has the evidence the suite demands, and
`qualification/records.json` is still empty. Connecting successfully is not
compatibility -- see [testing.md](testing.md) for what evidence a target must produce.

## Environment

All Python work happens in the project's virtual environment, never in the system
interpreter (Ubuntu marks it externally managed, and the pinned versions in
`requirements-dev.txt` are what CI runs):

```bash
scripts/ensure-venv.sh                       # creates .venv, installs the pins; idempotent
export PATH="$(scripts/ensure-venv.sh):$PATH"   # for commands run by hand
```

`build-and-test.sh` and every host-side script under `scripts/` do this themselves.
The venv sees the distribution's site-packages, so PyGObject and the GTK4/libadwaita
typelibs come from `apt` (`python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1`),
and the settings-app tests need `xvfb` -- without it they error out rather than skip.
The same applies on a lab machine: `python3 -m venv --system-site-packages` there too,
never `pip install --user`.

Run `./scripts/build-and-test.sh --full` before submitting changes. Missing required
tools fail the full suite. `--unit` runs the smaller developer loop only and does not
qualify a release. Source dependencies and images must be pinned before publication.
Every change carries its documentation: the `docs/` page, the skill, the README line
or the release note it affects is updated in the same change set (AGENTS.md).

## Static analysis (SonarQube Cloud)

The pinned linters in `build-and-test.sh` are the gate; SonarQube Cloud runs on top of
them and looks at what a line-oriented linter cannot see -- duplication across files,
cognitive complexity, unreachable state, and security hotspots -- for the project
`ventura8_wayland-vnc` under the `ventura8` organization.

The analysis settings live in [`sonar-project.properties`](../sonar-project.properties)
and are read by both the local run and CI, so a finding on a laptop is the finding CI
reports. Only per-run values (token, project version, branch) are passed on the command
line.

Locally, generate a user token at <https://sonarcloud.io/account/security> and keep it
out of the repository and out of your shell history:

```bash
read -rs SONAR_TOKEN && export SONAR_TOKEN   # paste; nothing is echoed
scripts/run-sonar-scan.sh                    # runs the suite, uploads coverage.xml, analyses
scripts/run-sonar-scan.sh --no-coverage      # reuse an existing coverage.xml
```

The script runs pytest from the project venv and hands Sonar the `coverage.xml` from
that same run, so the dashboard's coverage and the per-file >=90 % gate can never
disagree. The scanner itself runs from a digest-pinned container, like every other tool
image the project uses; it is the one linter container with network access, because it
has to reach SonarQube Cloud. `SONAR_HOST_URL` points the run at a self-hosted server
instead.

In CI, the `sonar` job in [`ci.yml`](../.github/workflows/ci.yml) does the same and then
waits for the quality gate, so a red gate fails the build rather than only colouring a
dashboard. It needs a `SONAR_TOKEN` repository secret, and it is skipped for pull
requests from forks -- GitHub withholds secrets there, and public PR CI must never
receive credentials.

Sonar findings are fixed in the code, never dismissed: the project's no-suppressions
rule (AGENTS.md) covers marking an issue "won't fix" or "false positive" on the
dashboard exactly as it covers a `# noqa`. If a whole rule is wrong for this project,
turn that rule off in the quality profile and say why, rather than silencing instances.

### Path arguments

A developer script that takes a path on its command line -- `check-coverage.py`,
`compile_catalogue.py`, `prepare-source.py`, `record-manual-input.py`, and the KVM
`make-edid.py` and `render-user-data.py` -- resolves it and refuses it unless it lies
under the working directory, this checkout or the system temporary directory, so a
mistyped or generated argument cannot read or overwrite anything else on the machine.
`settings_app_e2e_scenarios.py` accepts only a work directory under the temporary
directory, which is where its runner makes one. `publish-evidence.py` runs git inside
the evidence store (`cwd=`) instead of passing the store's path to git as an argument,
so no path can be read as a git option.

The fixture Dockerfiles pin their base by digest alone (a tag beside a digest is
never read, and only suggests a version the digest may not hold) and fetch upstream
archives with `ADD --checksum`, which checks the same sources.json digest the old
`curl | sha256sum -c` did before any build step can use the file. Linting that syntax
needs hadolint v2.14.0 or later, which `scripts/lint-containers.sh` pins.

## Safety and evidence

Do not attach fixtures to the personal session, restart its services, or reuse its
Android AVD. Use synthetic desktops and disposable test credentials. Never publish
APKs, passwords, personal screenshots, or raw host logs. No fake portal in E2E.

Native changes belong in separate correctness and workaround patches. Build them
against checksum-verified upstream sources. Test cursor disconnect, descriptor
cleanup, invalid buffer metadata, and encoding renegotiation under sanitizers.

Full RealVNC Android and desktop tests are mandatory for stable release. Missing
fixture infrastructure, APK provisioning, or hardware tests block qualification;
they are not skips. Public PR CI must not execute on the personal laptop.

## Translations

The settings window is translated into 101 languages -- every language on the
Ubuntu-Hello list plus the three regional variants that predate it; the CLI's JSON is not, because
scripts parse it. Strings are marked with `_()` where they are displayed, and with
`translatable()` where they are written somewhere other than where they are shown -- the
runtime's validation failures, which the CLI prints verbatim and the window
translates on display.

After adding or changing a marked string:

```bash
scripts/build-translations.sh extract
```

That refreshes `po/wayland-vnc.pot` and merges it into all 101 catalogues, leaving the
new entries empty. Fill them in each `po/<lang>.po`, then:

```bash
scripts/build-translations.sh compile
```

`scripts/build-translations.sh check` is what the pipeline and CI run: it fails if the
template is stale against the marked strings, or if any catalogue does not compile.
The test suite additionally refuses a catalogue with a missing or blank message, or
one that drops a `%s` or `%(name)s` placeholder -- a dropped placeholder crashes the
window at render time, not at build time.

To see the window in a language without changing your session:

```bash
WAYLAND_VNC_LOCALEDIR=build/locale LANGUAGE=ro wayland-vnc-settings
```

GNOME provisioning enables VNC only after password authentication and the credential
are configured. Explicitly setting a password also restarts the daemon when the
stored secret already matches, completing an interrupted prior update; this can
interrupt existing viewer connections even when reapplying the same password.
