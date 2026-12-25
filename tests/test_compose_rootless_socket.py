from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_compose_supports_an_explicit_rootless_docker_socket():
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "source: ${AVRONE_DOCKER_SOCKET:-/var/run/docker.sock}" in compose
    assert "target: /var/run/docker.sock" in compose
    assert "create_host_path: false" in compose


def test_env_example_documents_rootless_docker_socket_without_enabling_it():
    example = (ROOT / ".env.example").read_text()
    assert "# AVRONE_DOCKER_SOCKET=/run/user/1000/docker.sock" in example
