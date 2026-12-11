# Configuration

## Files

`citadelle.yml` describes the desired state. It can be recreated with
`citadelle configure`, but an installed instance must keep its names, paths,
UIDs and URLs.

`citadelle.secrets.yml` contains the secrets. During configuration:

- an internal value left empty is generated with a cryptographically secure
  generator;
- a provided value is kept as is;
- an external secret, such as a DNS token or an IMAP password, must be
  provided by the administrator;
- the MCP app password can be created by Nextcloud during a new installation;
- no value is renewed during a new generation.

Both files are excluded from Git. The `build/` bundle is excluded too, because
its `.env` files contain the same secrets.

## Storage

`installation.data_directory` sets the location of the services' persistent
data. `backup.repository` sets the location of the Restic repository.

The administrator prepares and mounts the disks. The paths listed in
`installation.required_mounts` must be real mount points when the installation
starts; an ordinary directory is not enough. Citadelle stops before any change
if one of them is missing.

The list can remain empty when a VPS or a simple installation keeps the data
on the main file system. Citadelle never automatically partitions or formats a
disk.

`installation.directory`, `installation.data_directory` and the mount points
are absolute paths made of letters, digits, `/`, `.`, `_` and `-` only, since
the installer uses them in shell commands.

Restic backups are part of the mandatory base. The repository can be created
by the first installation, but any rerun on an instance that already contains
Nextcloud requires this repository to be accessible with the configured
secret. The local repository cannot be located under the installation
directory or the data directory, to avoid a recursive backup.

## Service lifecycle

Optional services have two flags:

- `enabled: true` starts and maintains the service;
- `enabled: false` stops and removes its container, but keeps its data;
- `enabled: false` with `purge: true` also removes its configuration and its
  data managed by Citadelle.

`purge` defaults to `false` and can never be combined with `enabled: true`.
Purging AppAPI/HaRP also requires purging Lucarne, so that the ExApp and its
storage are first removed cleanly through AppAPI. Nextcloud and Caddy remain
mandatory and do not have this purge mechanism.

The installer first deploys and verifies the services that must remain active.
Disabling and purging only start after this preliminary validation. It then
runs a second verification of the complete final state before considering the
installation successful.

Before any update of an existing instance, the installer confirms that the SSH
session goes through WireGuard, stops the containers cleanly and creates a
consistent Restic backup. If stopping or backing up fails, the services already
stopped are restarted and no purge is executed. After this backup, any error or
interruption triggers an attempt to restart the services that were active
before the operation. This protection remains in place until the final
verification succeeds. A Restic restore is never started automatically, in
particular so as not to overwrite data after a possible partial application
migration.

Nextcloud has up to thirty minutes to finish installing or upgrading, and
each of the two verification phases has a maximum window of ten minutes.
Containers and their HTTP endpoints are retried every five seconds; the
installation continues immediately once they are ready. The recovery procedure
is only triggered after the relevant window expires.

Snapshots carry three tags: `citadelle`, `instance-<name>` and their type,
`pre-install` or `scheduled`. The retention policy selects the first two tags
together; it therefore cannot delete backups of another instance or old
untagged snapshots in the repository.

## Dynamic DNS

`network.ddns` updates a public name when the server's IP address may change.
It can remain disabled for a local installation or a VPS with a fixed address.

The DDNS engine is provider-agnostic. Each provider has an adapter that
declares its secrets and its update script. Adding a provider therefore does
not require changing the systemd service, the timer or the installation flow.
The only adapter currently shipped is Infomaniak; any other value is explicitly
rejected during validation.

The hostname and the interval are stored in `citadelle.yml`. The DDNS
credentials and password remain in `citadelle.secrets.yml`. The installer
creates a dedicated system account and a hardened systemd service. The
credentials are passed to `curl` through its standard input and do not appear
on its command line.

## WireGuard

WireGuard is Citadelle's mandatory network entry point, including for a local
installation. Each client device keeps its private key and declares only its
public key in `network.wireguard.peers`.

Before `citadelle configure`, each device must create its own key pair. The
WireGuard app can do this when creating an empty tunnel. On a system with the
`wg` command:

```bash
umask 077
wg genkey | tee client-private.key | wg pubkey > client-public.key
```

The value of `client-public.key` is entered in `citadelle.yml`. The
`client-private.key` file stays exclusively on the device concerned and must
never be copied into the project, the generated bundle or the server.

When the secrets file has none, Citadelle generates the server's private key
and produces in `clients/wireguard/` a sample configuration for each peer. The
administrator replaces the private key placeholder with the one kept on the
device, directly on that device. The bundle therefore never contains the
clients' private keys.

The server's private key must then be kept in `citadelle.secrets.yml`. On
each installation, the installer compares the corresponding public key with
that of the active interface before replacing a file. It thus refuses to
silently renew the server's identity and make existing clients unusable.

The `client_dns` address must be the server's WireGuard address. Citadelle
installs a resolver restricted to the VPN interface there and maps the service
names to it. A service URL can therefore use this address or a DNS name, but
never another local or public IP address.

The installation is deliberately performed in two runs. The first sets up
WireGuard and stops. The second must be launched from an SSH session that goes
through the tunnel; it then enables the firewall and starts the containers.
The firewall only publicly accepts the WireGuard UDP port and allows other
incoming traffic only from the VPN interface. Caddy publishes its ports on all
interfaces: ingress filtering is deliberately left to the firewall, which is
the single source of truth for network exposure.

## Docker

`installation.docker` sets the global configuration of the rootless Docker
engine: DNS servers and log rotation. Citadelle generates `daemon.json`,
compares it with the installed file and only restarts Docker if its content
changes.

By default, each container keeps three 10 MB log files with the `json-file`
driver. The application log level (`debug`, `info`, `warn`, etc.) is not
covered by this setting and must be configured separately for each service.

## Component versions

Component versions are not part of `citadelle.yml`. They are set by
`src/citadelle/versions.yml`, delivered with each Citadelle release and
validated before publication:

- `images`: the exact Docker references of Caddy and its builder, Nextcloud,
  MariaDB, Vaultwarden, Uptime Kuma, AppAPI HaRP and the Nextcloud MCP Server;
- `caddy_dns_modules`: the exact version of the Caddy DNS module of each
  supported TLS provider;
- `docker_packages`: the exact versions of the Docker engine's Debian
  packages;
- `lucarne.minimum_version`: the minimum Lucarne version accepted after
  installation.

Floating tags such as `latest` and `release` are rejected so that the same
release installs the same versions. The Nextcloud tag must start with its full
version, such as `35.0.3-apache`, so that the installer can check the upgrade
path. Each generated bundle contains a copy of `versions.yml`, also installed
next to `citadelle.yml` on the server, and `manifest.json` records the images
used.

Updating a component means changing `versions.yml`, testing the result, then
publishing a new release. Clients update by retrieving the release,
regenerating their bundle and running the installer again.

Nextcloud only supports upgrading one major version at a time and never
supports downgrades. Before stopping any service, the installer reads the
version recorded in Nextcloud's `config.php` and refuses to continue if the
bundle skips a major version or provides an older version. Nothing is changed
on the server in that case.

When an image reference changes, `docker compose up` pulls the image if needed
and recreates the affected container. After a successful installation
verification, Citadelle runs `docker image prune --all --force` in the service
account's rootless Docker engine. All images not referenced by any container
are then deleted, including those that do not come from Citadelle. Images
attached to a stopped container are kept. A failure of this optional cleanup
produces a warning without invalidating the installation.

The installer installs exactly the Docker package versions of `versions.yml`
and holds them with `apt-mark hold`, so that neither automatic maintenance nor
a manual `apt upgrade` changes them. When these versions change, it updates the
packages and restarts the rootless Docker engine while the services are
stopped for the pre-installation backup.

Caddy is an exception: its image is built locally from the generated
`Dockerfile`, in particular when a DNS module must be included. The installer
forces its rebuild with `docker compose up --build` on every run. The Docker
cache is still used, but any change to the `Dockerfile`, the base image or the
builder is actually taken into account.

## Nextcloud apps

Published apps and ExApps are installed from the Nextcloud App Store.
Citadelle thus installs Mail if needed. The App Store does not allow
installing a specific version: on each run, the installer therefore updates
every enabled app to its latest version compatible with the installed
Nextcloud. When Lucarne is enabled, AppAPI
deploys it from the Store and checks that its version is at least the one
given by `lucarne.minimum_version` in `versions.yml`; an older Lucarne is
updated. Each deployment or update is limited to 20 minutes: beyond that,
the installation stops with an error instead of waiting indefinitely, and can
be run again once the cause is fixed.

The Nextcloud MCP Server remains a standalone Docker service: it is not the MCP
Connector offered in the Store. Its official reference is set by
`images.nextcloud_mcp_server` in `versions.yml`.

## SSH

`installation.ssh` lets Citadelle manage SSH access for the
`installation.operator_user` account. Keys already present in
`authorized_keys` are kept and the configured public keys are added if needed.

Each computer allowed to connect must have its own key pair. The private key
stays exclusively on that computer; only its public key is added to
`authorized_keys`. Key generation and public key addition must therefore be
repeated for each new computer.

When `password_authentication` is `false`, the installer refuses to disable
password authentication as long as no valid public key is installed. It then
validates the configuration with `sshd -t` before reloading SSH and restores
the previous file on failure.

## Automatic maintenance

`installation.automatic_updates` controls Debian security updates.
Maintenance starts every day at the configured time, `02:00` by default.

The maintenance service first runs the Restic backup. Updates only start if
this backup succeeds. Citadelle disables the independent periodic trigger of
`unattended-upgrades` to guarantee this order.

The scheduled backup takes an exclusive lock also used by the installer, then
cleanly stops the active containers during the Restic copy. MariaDB and the
Nextcloud files thus belong to the same consistent state. Services are always
restarted after the copy, including on error or interruption. The
`forget --prune` retention then runs with services available, so as not to
prolong the downtime. Any backup, restart or retention error prevents Debian
updates.

Lucarne's persistent volume is backed up, including its database, its images
and its library of kept media. Its `downloads` directory, which is the
temporary cache automatically cleaned by Lucarne, is excluded from Restic
snapshots. A video marked for keeping is moved by Lucarne into the persistent
library and is therefore backed up.

Automatic reboots remain disabled by default. These updates concern Debian
packages, not the Docker engine, Docker images or Nextcloud apps, which are
updated by running the installer of a new Citadelle release.

## Access

Each published service has a full URL. Several services can share ports 80 and
443 when they use distinct names. Without DNS, they use the same IP address
with different ports.

TLS modes:

- `off`: HTTP, suitable for a local test or a trusted network;
- `internal`: local Caddy authority, whose root certificate must be
  distributed to clients. The installer also imports it into Nextcloud's own
  certificate store, which Nextcloud uses for its outgoing requests such as
  AppAPI heartbeats;
- `dns`: DNS validation, initially supported with Infomaniak.

A certificate from a public authority is always obtained through DNS
validation: since the firewall only accepts WireGuard from the Internet, the
authority cannot reach the server to validate it over HTTP.

## Mail

`mail.system` configures the messages sent by Nextcloud itself, in particular
notifications and password recovery. This configuration is independent of the
Mail app accounts. When it is enabled, `sender` contains the full sender
address and `smtp` accepts:

- `host`: name or address of the SMTP server;
- `port`: port between 1 and 65535;
- `security: auto`: SMTP connection with automatic upgrade to STARTTLS if the
  server advertises it, the usual behavior on port 587;
- `security: ssl`: implicit TLS, the usual behavior on port 465;
- `authentication`: whether the server requires credentials;
- `username`: user, mandatory when `authentication` is `true`, otherwise
  `null`.

The `mail.system.smtp_password` password is only mandatory with
authentication and remains in `citadelle.secrets.yml`. Nextcloud does not allow
forcing STARTTLS with its current setting: the `auto` mode uses STARTTLS when
the SMTP server advertises it. This behavior is described in the
[official Nextcloud documentation](https://docs.nextcloud.com/server/latest/admin_manual/configuration_server/email_configuration.html).

With `enabled: false`, `sender` and `smtp` must be `null`. Citadelle then sets
the Nextcloud mail mode to `null` so as not to leave an old SMTP configuration
active by mistake.

The `mail.accounts` entries describe external accounts. Each account has a
separate host, port, security and user for IMAP and SMTP. The corresponding
passwords are only stored in the secrets file.

The installer creates these accounts in Nextcloud Mail if they do not already
exist. It deploys neither an IMAP server nor an SMTP server.

## Nextcloud applications

`services.nextcloud.applications` declares the Nextcloud apps managed by
Citadelle: `bookmarks`, `calendar`, `contacts` and `photos`.

- `enabled: true` installs Bookmarks, Calendar or Contacts from the App Store
  if needed, then enables the app;
- Photos is provided by the Nextcloud image: `enabled: true` enables it and
  the installation stops with an error if it is abnormally missing;
- `enabled: false` disables the app without deleting its data.

An update therefore keeps existing bookmarks, calendars, contacts, albums and
files. Citadelle does not delete a Nextcloud app's data just because the app is
disabled.

`services.nextcloud.disabled_applications` accepts any Nextcloud app
identifier. Citadelle disables each app that is present and enabled, deletes
no data and emits a warning when an identifier is missing from the installed
version. Removing an identifier from the list does not automatically re-enable
the app.

An app enabled in `services.nextcloud.applications` cannot also appear in
`disabled_applications`. Mail is always managed by Citadelle. The
`cloud_federation_api`, `federatedfilesharing` and `lookup_server_connector`
apps, classified as always enabled by Nextcloud, are rejected in this list.

## Vaultwarden

`services.vaultwarden.signups_allowed` actually controls whether sign-ups are
open. On each installation, Citadelle removes only the `signups_allowed` and
`admin_token` keys from any persistent `config.json`: otherwise they could take
precedence over the generated configuration. Other settings created from the
admin interface are kept.

For a new instance, first leave `signups_allowed: true`, create the first
account, then set the value to `false`, validate, regenerate and rerun the
installation. The bundle's `POST_INSTALL.md` recalls this procedure. When the
accounts already exist, for example after a restore, use `false` directly.

Two separate secrets configure access to `/admin`:

- `vaultwarden.admin_access_token` is the plaintext token entered in the admin
  page;
- `vaultwarden.admin_token_hash` is its Argon2id hash in PHC format, passed to
  the container in `ADMIN_TOKEN`.

If both fields are empty, Citadelle generates a random token and its hash. If
only the plaintext token is provided, its hash is generated. If both are
provided, validation checks that they match. The plaintext token can remain
empty if the administrator does not want to copy it into the secrets file, but
the hash remains mandatory.

A hash can also be generated with the Vaultwarden image chosen in the
configuration:

```bash
docker run --rm -it vaultwarden/server:VERSION /vaultwarden hash
```

The plaintext token must be kept in a password manager. The PHC value, which
contains `$` characters, must be enclosed in single quotes in
`citadelle.secrets.yml`.
