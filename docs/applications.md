# Applications and services

This document presents Citadelle's application scope. It distinguishes
user-facing applications, Nextcloud apps and the technical components they
need to run.

The instance configuration remains the source of truth: an optional service is
only installed and maintained if its `enabled` flag is `true`.

## User-facing applications

- **Nextcloud**: file storage and sync, sharing and access point to Nextcloud
  apps;
- **Vaultwarden**: Bitwarden-compatible password manager, optional;
- **Uptime Kuma**: service monitoring, optional;
- **Nextcloud MCP Server**: standalone MCP access to Nextcloud, optional;
- **Lucarne**: Nextcloud ExApp deployed by AppAPI, optional.

Nextcloud and Caddy are part of the mandatory base. Vaultwarden, Uptime Kuma,
the MCP server, AppAPI/HaRP and Lucarne follow the choices declared in
`citadelle.yml`.

### First use of Vaultwarden

Citadelle never asks for or stores a vault's master password. During a new
installation, the administrator temporarily opens sign-ups, creates the first
account from the VPN, checks that it can log in, then closes sign-ups in the
configuration and reruns the installation. The `POST_INSTALL.md` file
generated with each bundle gives the steps tailored to the instance.

Access to the `/admin` page relies on two representations of the same token:
its plaintext value, entered in the page, and its Argon2id hash, passed to the
container. They are configured respectively by `admin_access_token` and
`admin_token_hash` in the secrets.

### First use of Uptime Kuma

During a new installation, Uptime Kuma asks for the first administrator account
to be created interactively. Its password is not stored by Citadelle, because
Uptime Kuma does not provide an official, stable interface to initialize this
account automatically. The generated `POST_INSTALL.md` gives the address to
open from the VPN. In `adopt` mode, it only asks to check the existing account,
and Citadelle does not change its credentials.

Citadelle then asks to create, or to check during an adoption, an HTTP monitor
`Nextcloud` targeting `http://nextcloud:80/status.php`. This address is
resolved on the shared Docker network and checks Nextcloud directly; it does
not cover Caddy, DNS or the TLS certificate.

### Connecting an MCP client

When the Nextcloud MCP server is enabled, its client address ends with `/mcp`.
The generated `POST_INSTALL.md` provides the exact URL and the commands to
register it in Claude Code. This is done on each client computer concerned,
with WireGuard active; Citadelle does not modify the administrator's
computers.

The Nextcloud app password configured in the MCP server is only used for
exchanges between these two services. It is not passed to the MCP client and
must not be entered in Claude Code.

## Nextcloud apps

Citadelle directly installs or configures the following apps:

- **Mail**, used as a client for external IMAP and SMTP accounts;
- **Bookmarks**, when this app is enabled in the configuration;
- **Calendar**, when this app is enabled in the configuration;
- **Contacts**, when this app is enabled in the configuration;
- **Photos**, when this app is enabled in the configuration;
- **AppAPI**, when its service is enabled;
- **Lucarne**, installed from the App Store as an ExApp when its
  configuration is enabled.

Nextcloud's system mail can also use an external SMTP provider. It is
configured separately from the Mail app accounts.

The recommended configuration also relies on the following functional apps,
most of which are shipped with Nextcloud:

- Files, file sharing and trash bin;
- Photos;
- Calendar;
- Contacts;
- Bookmarks;
- Text;
- PDF viewer;
- notifications;
- TOTP two-factor authentication;
- administration tools, including system information and log reading.

Other additional apps are kept during an adoption, but they are not all
explicitly installed by a new Citadelle installation. An app missing from the
configuration must therefore not be considered automatically managed by the
installer.

### Syncing bookmarks with Floccus

Floccus is a client installed on each device, not a server service. When
Bookmarks is enabled:

1. in Nextcloud, open `Personal settings > Security` and create a
   dedicated app password named `Floccus`;
2. install the Floccus extension or app on each device;
3. add an account of type `Nextcloud Bookmarks` with the Nextcloud URL, the
   relevant user and the app password;
4. choose bidirectional sync;
5. enable WireGuard before syncing, since Nextcloud is only reachable from the
   Citadelle VPN.

Each device must use its own app password. These client credentials are not
stored in the Citadelle configuration. On a mobile browser without extension
support, Floccus cannot write to the browser's native bookmarks; the bookmarks
then remain viewable from the Floccus app.

### Syncing Calendar and Contacts

On Android, DAVx5 can sync Calendar and Contacts with the device's local apps:

1. create an app password in Nextcloud dedicated to the device;
2. in DAVx5, add an account with the Nextcloud URL, the user and this app
   password;
3. select the address books and calendars to sync;
4. allow DAVx5 to access Android contacts and calendars;
5. keep WireGuard active during syncs.

Each device uses its own app password. Citadelle does not store these client
secrets and does not automatically disable any existing sync with another
provider.

### Photos and files

Nextcloud Photos displays the image files stored by Nextcloud Files. The
`Photos` folder is an ordinary file folder: the app does not create a second
copy of the images. Files and their associated information are therefore kept
when Photos is disabled and covered by the Nextcloud data backup.

### Migrating existing personal data

This migration is optional and is done after installation. It is not part of
Citadelle's automation, because the archives belong to each user and may come
from different providers.

Before any import, keep an intact copy of the exported archives. Google Takeout
can for example produce the formats described below, but the same steps apply
to compatible exports from other providers.

- **Contacts**: in the Contacts app, open the settings, then import the `.vcf`
  file or files into the chosen address book;
- **calendars**: in the Calendar app, import each `.ics` file into an existing
  calendar or a new one;
- **photos and documents**: copy the folders into Nextcloud Files from the web
  interface or with the Nextcloud sync client. Images placed in Files then
  appear in Photos.

First run a limited import when the archive is large, then check names, dates,
time zones, attachments and possible duplicates. Wait for indexing and sync to
finish before considering the migration complete.

The old sync must only be disabled after checking the data in Nextcloud and on
at least one client device. Citadelle never modifies the accounts or data kept
at the original provider.

### Recommended disabled apps

The recommended configuration disables the following apps:

- `nextcloud_announcements`: Nextcloud project announcements;
- `federation`: federation with other instances;
- `support`: access to the commercial support offering;
- `survey_client`: optional usage telemetry;
- `weather_status`: weather status using a third-party service;
- `webhook_listeners`: webhook calls from workflows;
- `recommendations`: collaborative file recommendations;
- `related_resources`: resources related to other users.

To apply this recommendation, add these identifiers to
`services.nextcloud.disabled_applications`; Citadelle does not impose them on
new installations. `cloud_federation_api`, `federatedfilesharing` and
`lookup_server_connector` are kept because Nextcloud classifies them among its
always-enabled apps.

`serverinfo` and `bruteforcesettings` are also kept, the latter helping to
protect against repeated login attempts.

The following apps remain enabled by default, but an administrator can add
them to `disabled_applications` after assessing their use:

- `files_downloadlimit`;
- `files_reminders`;
- `logreader`;
- `password_policy`;
- `privacy`;
- `sharebymail`;
- `twofactor_totp`;
- `user_status`.

The legacy Citadelle theme is no longer part of the project. An old instance
may still have it enabled until its adoption, but a new installation must
neither install nor maintain it.

## Technical components

The following components are essential for the applications to work, but are
not themselves user-facing applications:

- **Caddy**: reverse proxy and TLS termination;
- **MariaDB**: Nextcloud database;
- **Nextcloud Cron**: background job execution;
- **AppAPI/HaRP**: deployment of and communication with ExApps;
- the rootless Docker network shared between Caddy and the published services.

## Host infrastructure services

Citadelle also installs or configures:

- WireGuard, the only network entry point;
- the internal DNS provided by dnsmasq;
- the nftables firewall;
- dynamic DNS when enabled;
- Restic backups;
- Debian maintenance and automatic updates.

These services protect and maintain the whole system, but are not exposed as
web applications.
