# Citadelle installer architecture

## Scope

Citadelle exclusively targets a Debian 13 host that is already installed and
accessible to an administrator with `sudo`. Docker runs in rootless mode under
a dedicated service account.

Citadelle does not provide a mail server. It can configure the Nextcloud Mail
app as a client of any IMAP- and SMTP-compatible provider.

## Lifecycle

1. `citadelle configure` creates `citadelle.yml` and
   `citadelle.secrets.yml`.
2. `citadelle validate` checks the configuration without changing the machine.
3. `citadelle generate` produces a self-contained bundle in `build/`.
4. the first run of `install.sh` sets up WireGuard, then waits for a
   reconnection through the VPN;
5. the second run enables filtering, installs the services and runs
   `verify.sh`.

The final verification checks the complete state of each Compose project,
WireGuard, the firewall, the internal DNS, Nextcloud and its apps, the web
addresses on the VPN, as well as the DDNS, backup and maintenance timers when
they are enabled. A partially started installation is therefore reported as
incomplete.

The bundle also contains `SHA256SUMS`. Before any action on the host, the
installer checks each checksum and rejects missing, extra or unexpected-type
files. This check detects corruption or modification of the bundle; it does
not replace a cryptographic signature to guarantee its origin.

After this check, the installer enforces restrictive permissions on the bundle
and only on the service files it copies. It therefore does not depend on Unix
modes being preserved during transfer and does not modify unknown files found
during an adoption. The source bundle is never deleted automatically.

The general configuration contains no secrets. The secrets file is created
with restrictive permissions, excluded from Git and kept between two
generations. An existing secret is never implicitly replaced.

Containers managed directly by Citadelle use immutable image references or
precise version tags, and the Docker engine packages are pinned to exact
versions. Published Nextcloud apps use their App Store channel and are updated
on each installation; AppAPI handles the deployment of ExApps, including
Lucarne.

## New deployment and adoption

`instance.deployment: new` allows missing resources to be created.

`instance.deployment: adopt` takes over the names, paths and secrets of an
existing installation. The installer must refuse any ambiguous re-creation and
only modify resources whose configuration differs.

When an instance already exists, its containers are stopped cleanly and a
Restic backup is created before any change. A failure restarts the previously
active projects and forbids any purge. For an optional service,
`enabled: false` only removes its execution; `purge: true`, also explicit, then
allows its managed data to be deleted.

## Networks

WireGuard is Citadelle's only public entry point. The firewall accepts its UDP
port on external interfaces and restricts other incoming connections to VPN
peers. Caddy publishes its ports on all interfaces, and the firewall remains
the single source of truth for ingress filtering.

Each service keeps its own Compose project. The external `proxy` network
connects Caddy to the published services. Nextcloud keeps an internal network
for MariaDB and an egress network dedicated to the Cron container.

Access URLs are explicit in the configuration. They can use names resolved by
the VPN's internal DNS or directly the server's WireGuard address with
distinct ports, without assuming a public domain name exists.

## Evolving DNS TLS providers

DNS modules added to the Caddy binary by `xcaddy` are a special case: without
an explicit version, an identical rebuild may download a different version of
the module. Each supported provider must therefore be declared in
`src/citadelle/tls.py` with its Go module path, and its exact version must be
set in `caddy_dns_modules` in `src/citadelle/versions.yml`, compatible with
the Caddy and builder images of the same file. The generated Dockerfile combines
these two values as `module@version`.

When adding a provider or updating Caddy, the change must check the
compatibility matrix published by the module, update the pinned version if
needed and add a test of the generated Dockerfile. If the provider requires
other credentials or a different Caddyfile syntax, its adaptation must also
cover the schema, the configuration wizard, the secrets and the affected Caddy
templates. A floating version or a missing version is not allowed.
