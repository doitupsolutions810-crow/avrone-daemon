# Rootless Docker for AVRONE

The Compose deployment needs a Docker API endpoint to create and manage agent
containers. The default `/var/run/docker.sock` usually belongs to the host's
system Docker daemon. Access to that socket is effectively administrative
control of that daemon and can expose the host to a compromised AVRONE process.

Where practical, run AVRONE against a **rootless Docker Engine** owned by a
dedicated, unprivileged host account. This reduces the authority of the daemon
that AVRONE controls; it does not make the Docker API harmless or remove the
need to protect AVRONE itself.

## Configure the socket

1. Install and start rootless Docker Engine using Docker's official rootless
   setup for the host operating system.
2. Identify the daemon owner's numeric UID/GID and the socket path. A common
   Linux path is `/run/user/1000/docker.sock`; do not assume UID 1000 on every
   host.
3. Set these values in the deployment `.env` file, matching the rootless
   account and socket permissions:

   ```dotenv
   AVRONE_UID=1000
   AVRONE_GID=1000
   DOCKER_GID=1000
   AVRONE_DOCKER_SOCKET=/run/user/1000/docker.sock
   AVRONE_RUNNER=docker
   AVRONE_AGENT_CONTAINER=persistent
   AVRONE_ALLOW_NETWORK=false
   ```

4. Start with `docker compose config --quiet`, then `docker compose up --build`
   and run `avrone-cli doctor` inside the service.

The Compose file mounts the configured socket read/write at
`/var/run/docker.sock`, where the Docker CLI expects it. It uses
`create_host_path: false`, so a missing socket is not silently replaced with a
directory. Until the fail-closed `auto` runner policy is present in the deployed
revision, set `AVRONE_RUNNER=docker` explicitly; never rely on an `auto` setting
that could fall back to host execution. With the fail-closed policy, `auto`
must refuse startup when Docker is unavailable and must never move agent
commands to the host shell.

## Security boundary

Rootless Docker narrows the daemon's host authority, but any process with write
access to its socket can still control all containers and resources managed by
that rootless daemon, inspect their configuration, and mount files accessible
to that account. Use a dedicated host account, keep its home and secrets
minimal, do not mount the socket into agent containers, keep the AVRONE API
loopback-bound or authenticated, and prefer `AVRONE_AGENT_CONTAINER=persistent` so each agent receives a
long-lived container mounting only its own `/agent` directory. The mode drops
all Linux capabilities, disables privilege escalation, and applies PID, memory
and CPU limits. Set `AVRONE_ALLOW_NETWORK=true` only where outbound access is
required. The alternative `AVRONE_AGENT_DOCKER_ISOLATE=1` creates a throwaway
container per command; persistent mode takes precedence if both are enabled.

This is not a Docker socket proxy or an API authorization layer. Do not expose
the socket over TCP or to untrusted networks.
