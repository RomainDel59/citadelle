# Citadelle

Citadelle generates and installs a set of personal services on Debian 13:
Nextcloud, Vaultwarden, Uptime Kuma, AppAPI/HaRP, Lucarne and a Nextcloud MCP
server. All services are optional, except Nextcloud and Caddy in the first
version.

Citadelle does not provide a mail server. The Nextcloud Mail app can be
connected to any IMAP- and SMTP-compatible provider.

## Principles

- configuration before any change to the server;
- Debian 13 support only;
- rootless Docker under a dedicated account;
- access by IP, local name or domain;
- HTTP for a test environment, automatic, internal or DNS-based HTTPS for
  production;
- secrets kept separate from the configuration and never versioned;
- generated, reproducible installation files;
- mandatory Restic backup, followed by Debian security updates at 02:00 by
  default;
- idempotent installation and an adoption mode for an existing instance.
- mandatory WireGuard: services are only exposed inside the VPN.

## Development

Create the Python environment:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

On Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
```

## New installation

### Prerequisites

Citadelle is installed on a machine that already has:

- Debian 13 installed;
- a working network connection;
- an administrator account allowed to use `sudo`;
- working SSH access, or another way to transfer the generated bundle and open
  a terminal on the server.

Preparing the installation media, configuring the BIOS and installing Debian
are outside Citadelle's scope. No other component of the Citadelle base,
including Docker, needs to be installed beforehand.

If the server sits behind a router that assigns it a local address via DHCP,
the administrator must manually reserve a stable address for it in the router
configuration. This step depends on the hardware and cannot be automated by
Citadelle. It is not needed for a VPS or a remote server that already has a
fixed IP address.

When the server is behind a router, the administrator must also forward the
chosen WireGuard UDP port to it. On a VPS, the same port must be allowed in the
provider's firewall or security group. No application port or SSH port may be
opened publicly.

When data or backups must reside on separate disks, the administrator must
also prepare their file systems and mount them before installation. Citadelle
checks the mount points declared in the configuration, but never partitions or
formats a disk.

The Restic repository specified in the configuration must be available during
any adoption or update. The first installation can initialize a new
repository. An existing instance is briefly stopped and backed up before any
change; on failure, its containers are restarted and the installation stops.

Each generated bundle contains a `POST_INSTALL.md` for the few remaining manual
steps and a `RECOVERY.md` tailored to the instance. The general restore
procedure and its precautions are described in
[docs/restore.md](docs/restore.md). The scope of the installed applications and
components is presented in
[docs/applications.md](docs/applications.md).

### Configuration and installation

Configure the instance:

```bash
citadelle configure
```

If SSH management is enabled, create a separate key pair on each computer that
will connect to the server, then enter each public key during configuration.
Private keys stay on their respective computers and must never be copied into
Citadelle.

Also create a WireGuard key pair on each device that will access Citadelle.
During configuration, provide only each device's public key. Its private key
stays on the device and will be inserted locally into the profile generated
under `clients/wireguard/`.

This command creates two files ignored by Git:

- `citadelle.yml`: topology, paths, services and IMAP/SMTP accounts;
- `citadelle.secrets.yml`: provided or generated secrets, permissions `0600`.

Validate, then generate the bundle:

```bash
citadelle validate
citadelle generate
```

Transfer `build/citadelle` to the Debian 13 server, then run:

```bash
sudo --preserve-env=SSH_CONNECTION /bin/sh ./scripts/install.sh
```

The bundle contains the secrets needed for installation. It must be
transferred to a location reserved for the administrator. The installer checks
its integrity and then enforces restrictive permissions itself, without relying
on the permissions preserved by the transfer tool.

On the first run, the installer sets up WireGuard, then stops before the
firewall and the services. Import the file generated in `clients/wireguard/`
on a device, bring up the tunnel, reconnect over SSH to the server's WireGuard
address and run exactly the same command again. This second run checks that
the session comes through the VPN, enables network filtering, then completes
the installation.

Explicitly preserving `SSH_CONNECTION` lets the installer, launched with
`sudo`, check that the session goes through WireGuard. A later run from the
VPN applies changes idempotently. The installer refuses to continue from the
public interface or the local network so as not to expose the services
temporarily.

After a complete installation, the transferred bundle still contains a copy of
the secrets. Citadelle does not delete it automatically, since it may be needed
for a rerun. The administrator must keep it in a protected location or delete
it manually when it is no longer needed.

### Updating Citadelle

The versions of all components (Docker images, Caddy DNS module, minimum
Lucarne version) are set by `src/citadelle/versions.yml`, delivered with each
Citadelle release. `citadelle.yml` contains no version: updating an instance
only requires retrieving the new release, then running again:

```bash
citadelle validate
citadelle generate
```

and the installer from the VPN, as for the installation. The installer backs
up the instance before any change.

Nextcloud can only be upgraded one major version at a time and never
downgraded. Before stopping anything, the installer compares the installed
Nextcloud version with the one provided by the bundle and stops if the
upgrade skips a major version or goes back to an older version. Releases must
then be installed one after the other.

## Adopting the legacy instance

The local `citadelle.yml` file already contains the non-secret settings of the
original instance and uses `instance.deployment: adopt`.

During a migration, the old `.env` files can be imported from their original
location without displaying their values:

```bash
citadelle import-secrets --services-dir /path/to/old/services
```

Values that do not exist locally remain empty in `citadelle.secrets.yml`. They
must be filled in before `validate` and `generate`. An existing secret is never
replaced automatically.

## Tests

```bash
python -m unittest discover -s tests -v
```

The detailed design is described in [docs/architecture.md](docs/architecture.md).

## License

Citadelle is proprietary software with publicly visible source code. It is not open source.

- **Evaluation is free:** you may install and test Citadelle on your own systems, without real data or real users.
- **Production use requires a commercial license.** Contact romain.delecambre@gmail.com.
- **Contributions are welcome** under the [Contributor Assignment Agreement](CLA.md).

See [LICENSE.md](LICENSE.md) for the full terms.
