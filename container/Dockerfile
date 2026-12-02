# The Crosscheck dev container: Kiro Crew 0.14.0 with the Claude Code and Codex harnesses.
# Every version is pinned. The base image is Kiro's official release, pinned by digest.
FROM ghcr.io/kirodotdev/kirocrew:0.14.0@sha256:92d83f74263d1ccec7d7eb4742920c60654c5ba1bf46fee8a01f75d61aaacabc

ARG TARGETARCH
ARG NODE_VERSION=24.22.3
# From https://nodejs.org/dist/v24.22.3/SHASUMS256.txt
ARG NODE_SHA256_arm64=261af2af250dfd7e9f25cf151d1b2713a0adf8f10a9ad116c4947f68627affe8
ARG NODE_SHA256_amd64=061ec3e3062115705b56b51fa9cc330ab50d34b6969387d4e4b1a50c6809acc2

USER root

# Node for the two harness CLIs and their ACP adapters. The image has no tar or xz,
# so Python unpacks the checksummed archive.
RUN set -eu; \
    case "$TARGETARCH" in \
      arm64) arch=arm64; sum="$NODE_SHA256_arm64" ;; \
      amd64) arch=x64; sum="$NODE_SHA256_amd64" ;; \
      *) echo "unsupported architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    file="node-v${NODE_VERSION}-linux-${arch}.tar.gz"; \
    curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/${file}" -o "/tmp/${file}"; \
    echo "${sum}  /tmp/${file}" | sha256sum -c -; \
    python3 -c "import tarfile,sys; tarfile.open(sys.argv[1]).extractall('/opt', filter='tar')" "/tmp/${file}"; \
    rm -f "/tmp/${file}"; \
    for b in node npm npx; do ln -sf "/opt/node-v${NODE_VERSION}-linux-${arch}/bin/${b}" "/usr/local/bin/${b}"; done; \
    node --version

# The harnesses and adapters install from a committed lockfile, so a rebuild gets the same tree.
COPY harness/package.json harness/package-lock.json /opt/harness/
RUN cd /opt/harness \
 && npm ci --no-fund --no-audit \
 && for b in claude codex claude-agent-acp codex-acp; do ln -sf "/opt/harness/node_modules/.bin/${b}" "/usr/local/bin/${b}"; done \
 && claude --version && codex --version \
 && test -x /usr/local/bin/claude-agent-acp && test -x /usr/local/bin/codex-acp

USER kirocrew
WORKDIR /home/kirocrew
