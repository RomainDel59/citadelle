# Restoring a Citadelle instance

Each generated bundle contains a `RECOVERY.md` file tailored to the instance.
It is the operational procedure to follow: data paths, service account, Restic
repository and instance tag are already filled in.

## Safety principles

A restore is never automatic. It can simultaneously replace the Nextcloud
data, the MariaDB files, the Compose configurations and the Docker volumes. The
administrator therefore explicitly chooses the snapshot and checks its content
before stopping the services.

Restic must first restore the snapshot to a temporary area outside the
repository. Putting files back in place then only concerns the directories
managed by Citadelle. A direct restore to `/` is forbidden by the procedure,
because an interruption could leave the system in a partial state.

The WireGuard configuration is handled separately. Replacing it from a session
that depends on this VPN can cut off the only administrative access to the
server; this operation requires a local console or the provider's console.

## Nextcloud consistency

Scheduled and pre-installation snapshots are created after the containers have
been stopped cleanly. The MariaDB files, the Nextcloud data and the
configuration therefore belong to the same state and must be restored
together. Restoring only the database or only the files is not a complete
Citadelle restore.

Once back online, `occ maintenance:data-fingerprint` informs sync clients that
the server comes from an earlier state. The Citadelle verification must succeed
before automatic maintenance is re-enabled.

References:

- [Restic restore](https://restic.readthedocs.io/en/stable/050_restore.html);
- [Nextcloud restore](https://docs.nextcloud.com/server/stable/admin_manual/maintenance/restore.html).
