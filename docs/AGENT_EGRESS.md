# Agent egress networking

AVRONE's preferred agent-network mode is AVRONE_AGENT_NETWORK_MODE=proxy.

In this mode, each persistent agent receives its own Docker --internal bridge network.
Only that agent container and avrone-agent-egress-proxy are attached to the bridge.
The proxy is dual-homed on its dedicated egress network; the agent has no direct route to
the internet. AVRONE injects HTTP_PROXY and HTTPS_PROXY into each docker exec.

The bundled proxy validates DNS results as public addresses and supports HTTP GET/HEAD
and HTTPS CONNECT on port 443. It rejects private/local targets, URL credentials, other
ports, request bodies and non-HTTP schemes. This is filtered web egress, not arbitrary TCP.

netcat-openbsd and socat are installed in the agent sandbox image for diagnostics and
local port plumbing. They can test reachability to the proxy (for example:
nc -vz avrone-agent-egress-proxy 3128), but they do not bypass the proxy policy or create
unrestricted outbound sockets. Arbitrary outbound TCP, UDP, SSH and non-443 tunnels remain blocked.

Keep AVRONE_ALLOW_NETWORK=false in the AVRONE host service: this leaves host-side network
tools disabled while agent containers use only the explicit proxy path. direct mode requires
a separate explicit AVRONE_ALLOW_NETWORK=true opt-in and is not the recommended default.
