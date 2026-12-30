FROM claude-manager
USER root
RUN apt-get update -q && apt-get install -y -q --no-install-recommends python3
COPY --chmod=755 fake_claude.py /usr/local/bin/claude
USER claude
