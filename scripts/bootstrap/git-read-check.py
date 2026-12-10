#!/usr/bin/env python3
"""Bootstrap check of a configured GitHub HEAD using only an OpenShell placeholder."""

import base64
import os
import re
import subprocess
import tempfile

def repository_url() -> str:
    """Return the configured HTTPS URL after validating the repository target."""
    repository = os.environ.get("RAG_GITHUB_REPOSITORY", "")
    if not repository:
        raise SystemExit("RAG_GITHUB_REPOSITORY is required. Set it to owner/repository.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", repository):
        raise SystemExit("RAG_GITHUB_REPOSITORY must be owner/repository")
    expected = f"https://github.com/{repository}.git"
    url = os.environ.get("RAG_GIT_URL", expected)
    if url != expected:
        raise SystemExit("RAG_GIT_URL must be the GitHub HTTPS .git URL matching RAG_GITHUB_REPOSITORY")
    return url


def authorization_header() -> str:
    """Encode a placeholder for Git Basic auth, refusing raw tokens and TLS bypass."""
    placeholder = os.environ.get("GITHUB_TOKEN", "")
    if not placeholder.startswith("openshell:resolve:env:") or placeholder == "openshell:resolve:env:":
        raise SystemExit("Missing OpenShell placeholder. Raw credentials are refused.")
    if os.environ.get("GIT_SSL_NO_VERIFY", "").lower() not in ("", "0", "false"):
        raise SystemExit("TLS bypass refused")
    encoded = base64.b64encode(f"x-access-token:{placeholder}".encode()).decode()
    return f"Authorization: Basic {encoded}"


def git_environment(scratch: str) -> dict[str, str]:
    """Build an isolated Git environment while retaining explicit CA trust paths."""
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": scratch,
        "XDG_CONFIG_HOME": scratch,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CEILING_DIRECTORIES": os.path.dirname(scratch),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/bin/false",
        "SSH_ASKPASS": "/bin/false",
    }
    for key in ("SSL_CERT_FILE", "SSL_CERT_DIR", "GIT_SSL_CAINFO", "GIT_SSL_CAPATH"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def read_head(url: str, auth_header: str, scratch: str) -> str:
    """Read remote HEAD with verified TLS and return output without raw diagnostics."""
    try:
        result = subprocess.run(
            ["/usr/bin/git", "-c", "credential.helper=", "-c", "http.extraHeader=",
             "-c", "http.sslVerify=true", "-c", "http.followRedirects=false",
             "-c", f"http.{url}/.extraHeader={auth_header}",
             "ls-remote", "--exit-code", url, "HEAD"],
            cwd=scratch, env=git_environment(scratch), check=True,
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        raise SystemExit("Git read failed. Inspect scoped gateway decisions without exposing HTTP headers.") from None
    heads = [line for line in result.stdout.splitlines()
             if re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\tHEAD", line)]
    if len(heads) != 1:
        raise SystemExit("Git read returned no HEAD. Check the repository has a committed default branch.")
    return heads[0]


def main():
    """Validate settings, run the isolated read check and display its result."""
    url = repository_url()
    auth_header = authorization_header()
    with tempfile.TemporaryDirectory(prefix="rag-git-read-") as scratch:
        print(read_head(url, auth_header, scratch))


if __name__ == "__main__":
    main()
