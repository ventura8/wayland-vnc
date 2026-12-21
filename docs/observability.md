# Better Stack errors and analytics

Both channels are enabled by default and independently opt-out. Valid ingestion
configuration is still required; an unconfigured installation sends no data. The installed CLI,
GTK settings app and terminal launcher share `wayland_vnc.telemetry`. No additional
Python package is required: errors use the documented Sentry envelope protocol,
and analytics use Better Stack's JSON HTTP ingestion. This small transport avoids
shipping different SDK versions across deb, rpm, Arch, AppImage, Flatpak and Snap.

## Configure

Provision ingestion credentials in a private environment file outside the source
tree; restrict it to mode 600. Never use a team API token as a client token, bundle
a Logs token in a public release, or reuse another project's source. Obtain the
DSN and Logs token from the respective Better Stack ingestion pages.

| Environment variable | Purpose |
| --- | --- |
| `WAYLAND_VNC_TELEMETRY_ERRORS=0` | Opt out of sanitized error reports; unset or `1` enables |
| `WAYLAND_VNC_BETTER_STACK_DSN` | Errors application DSN |
| `WAYLAND_VNC_TELEMETRY_ANALYTICS=0` | Opt out of operational analytics; unset or `1` enables |
| `WAYLAND_VNC_BETTER_STACK_HOST` | Logs ingestion hostname, without scheme or path |
| `WAYLAND_VNC_BETTER_STACK_TOKEN` | Logs source ingestion token |
| `WAYLAND_VNC_TELEMETRY_ENVIRONMENT` | `production`, `staging`, or `test`; defaults to production |

Source a trusted private file with `set -a; . /path/to/private.env; set +a` before
launching the CLI or settings app. Do not paste credentials into shell arguments or
issue reports. Preferences apply to the process and its children. To opt out, set
`WAYLAND_VNC_TELEMETRY_ERRORS=0` and `WAYLAND_VNC_TELEMETRY_ANALYTICS=0` in that file,
then relaunch the application. Either channel can be disabled independently.
Unsetting a preference restores its enabled default. This integration does not
change or restart the host's systemd user service.

`wayland-vnc telemetry --json` reports the `enabled` preferences separately from
active `errors` and `analytics` destinations, plus environment, release and delivery
counts without showing credentials. Invalid endpoint configuration
disables the affected destination. Only HTTPS Better Stack ingestion hosts are
accepted; userinfo, query strings, ports and redirects are not accepted as alternate
destinations. An invalid DSN does not disable independently configured analytics.

`wayland-vnc telemetry --test --json` sends one synthetic error and one synthetic
analytics event to whichever channels are enabled, always tagged `environment=test`
and `operation=smoke`. It exits nonzero when nothing is enabled or a send did not
complete successfully. HTTP success alone is not proof: find the event for each enabled channel in Better Stack with the exact release,
environment and operation before relying on the setup.

## Data contract and privacy

Errors include the built-in exception class (other classes become
`ApplicationError`), release, environment, operation, handled status, and up to 32
owned Python source frames with relative module names, function names and line
numbers. The exception message is replaced with `Details omitted for privacy`.
No locals, source text, breadcrumbs, exception causes, absolute paths, hostnames,
user IDs, environment dumps, command arguments, URLs, credentials, clipboard contents,
screenshots or screen pixels are collected. Better Stack necessarily receives the
network connection's source IP; the application sends no user identity field.

Analytics use a closed vocabulary: `operation.started`, `operation.completed`, and
`operation.failed`. Dimensions are `service`, `release`, `environment`, and an
allowlisted operation. `duration_ms`, `exit_code`, `schema_version`, and
`rate_limit_seconds` are numeric. CLI operations report elapsed time and exit status;
settings actions report successful changes and handled errors. These are operational
signals, not a census of users or sessions.

Errors and analytics have separate credentials and endpoints. Normal activity never
creates an Errors issue. Main-thread and background-thread exception hooks preserve
the original handlers; explicit handlers cover CLI, GTK dialogs and TUI failures.
Cancellation and `SystemExit` do not become uncaught crash reports.

## Delivery limits

Each process has a 64-item memory queue, a daemon worker, a two-second socket timeout,
and a two-second shutdown drain. Errors are limited to one per operation and class
per minute; analytics to one per event and operation per minute. Counts therefore
represent retained signals, not exact operation totals or unbiased failure rates.
The queue has no disk spool or retry mechanism. HTTP failures, rate limits and full
queues can lose events. There is no cross-process or account-wide spending cap.
DNS or TLS stalls may outlive the socket timeout, but only on the daemon worker;
the UI does not wait for each send. Failure to start the worker disables telemetry
without preventing application startup. GTK callback errors keep reporting active. Shutdown can abandon pending events.

Python drains before `exec` transfers control to a native VNC server. A launch
attempt is not a successful connection. Native server crashes, C-level crashes,
SIGKILL and complete desktop failures need separate native monitoring; this release
does not claim to capture them. Errors in telemetry transport do not recursively
report themselves. No raw application log forwarding is installed.

## Operations and verification

The maintainer setup uses the European region with 90-day source retention:

- [Logs source 3006557](https://telemetry.betterstack.com/team/t657889/sources/3006557/data-ingestion)
- [Errors application 3006558](https://errors.betterstack.com/team/t657889/applications/3006558/data-ingestion)
- [Operations dashboard](https://telemetry.betterstack.com/team/t657889/dashboards/1259629)

The dashboard's three queries were verified against received v1.0.5 test events:
observed events by operation, observed events by release, and average CLI duration.
Duration includes only timed CLI completion/failure events, excluding starts,
synthetic smoke and untimed GUI/TUI events. Every series carries its environment.
Four labels (`event`, `operation`,
`release`, `environment`) and the `operation_duration_ms` average/maximum extraction
apply to new data only. No historical rebuild was requested. No production alert
or notification-delivery claim is made from synthetic test traffic.

Exclude `test` and `operation=smoke` from production alerts. Group production errors
by release and operation; investigate new groups and regressions before release.
Distinguish no received reports from a healthy application: offline clients, missing
configuration, opt-outs and dropped events all affect reporting. Do not install an
uptime heartbeat for an intermittently running desktop app.

Use the connector's current `query_help` before constructing SQL. Analytics fields
live inside `raw`; extract numeric duration with `Nullable(Int64)`, not a string.
Saved aggregate dashboard charts require metrics extracted from logs; raw-log queries
belong in Explore. Never present a chart or alert as verified until its query succeeds
against received data and notification delivery has been checked.

## Lessons carried over

Reviewed the RoRadio agent's `RoRadio-Better-Stack-handoff.md` and the Whisper Pro ASR
agent's [PR 85](https://github.com/ventura8/Whisper-Pro-ASR/pull/85) guidance on
21 December 2026. Applied their separation of Errors and Logs, independent credentials,
numeric timings, bounded dimensions, privacy filtering before transport, duplicate
limiting, bounded shutdown, synthetic signal separation and ingestion verification.
Their outstanding deployment/token/symbol gaps are not evidence that a new integration
is live. This Python product transmits relative source locations directly and does not
claim native symbol upload support.
