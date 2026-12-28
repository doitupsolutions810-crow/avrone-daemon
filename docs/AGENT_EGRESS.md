# Agent egress networking

AVRONE's agent network mode defaults to `none`. The optional `proxy` mode must
be explicitly selected with `AVRONE_AGENT_NETWORK_MODE=proxy`; it does not enable
host-side network tools and does not require setting `AVRONE_ALLOW_NETWORK=true`.

## Topology and setup

Each agent gets its own Docker `--internal` bridge. Only that agent and
`avrone-agent-egress-proxy` join the bridge. The proxy is also attached to a
dedicated outbound bridge named `avrone-agent-egress`. The agent has no direct
internet route; AVRONE injects HTTP_PROXY/HTTPS_PROXY into its Docker exec sessions.

Build and start the proxy with the checked-in script:

```sh
AVRONE_EGRESS_ALLOWED_HOSTS=api.github.com,github.com,raw.githubusercontent.com \
  ./scripts/avrone-egress-proxy-up.sh
```

The script builds the Node base image from `Dockerfile.egress`, creates the
outbound bridge if needed, and starts one hardened, restartable proxy container.
It publishes no host port. The container has a read-only root filesystem, dropped
Linux capabilities, no-new-privileges, bounded memory/CPU/PIDs, and an HTTP health
check at `/_health`. It fails when the named proxy container already exists rather
than deleting or replacing a running service. Inspect it with:

```sh
docker inspect -f '{{.State.Health.Status}}' avrone-agent-egress-proxy
docker logs avrone-agent-egress-proxy
```

When the proxy is healthy, the agent pool attaches it to each per-agent internal
network as that agent is created. Removing the proxy or its outbound network makes
new proxy-mode agent creation fail closed. Stop the named proxy explicitly when
disabling this feature; do not enable proxy mode before the health check is green.

## Destination policy

`AVRONE_EGRESS_ALLOWED_HOSTS` is a comma-separated list of exact DNS names.
Empty means deny every destination. Wildcards, IP literals, URLs, paths and ports
are rejected. Matching is exact (case-insensitive after DNS normalization); subdomains
are not implicitly included.

The proxy also resolves every destination and rejects the request if any DNS answer
is non-public. HTTP forwarding supports only GET/HEAD on port 80 and rejects request
bodies. CONNECT is restricted to port 443 and the same exact hostname allowlist.
CONNECT remains an opaque TCP tunnel, not deep TLS/application inspection; therefore
the allowlist should contain only operator-approved HTTPS services. Do not claim that
the proxy proves the protocol inside a TLS tunnel.

This is restricted outbound access, not arbitrary internet access. DNS to private,
loopback and link-local destinations, unlisted domains, alternate ports, UDP and
direct agent networking remain disallowed. Because CONNECT is an opaque TCP tunnel,
never allowlist a destination that exposes SSH or another non-HTTPS service on port
443. SSH to non-allowlisted hosts is not reachable through this proxy. The host-side
network tools remain disabled when `AVRONE_ALLOW_NETWORK=false`.

Use an allowlist no broader than the services required for the agent workflow. For
example, include GitHub API and raw-content hosts only when agents need those
services. This is not a general-purpose browser proxy.
