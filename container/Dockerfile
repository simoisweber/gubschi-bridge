# The empty shell Claude lives in. Add your own tools in another Dockerfile that starts with
#   FROM gubschi-bridge
# and name its folder as "environment" in the settings.
FROM debian:stable-slim
RUN apt-get update -q && apt-get install -y -q --no-install-recommends ca-certificates curl git socat procps \
 && curl -fsSL https://downloads.claude.ai/keys/claude-code.asc -o /etc/apt/keyrings/claude-code.asc \
 && echo "deb [signed-by=/etc/apt/keyrings/claude-code.asc] https://downloads.claude.ai/claude-code/apt/stable stable main" \
    > /etc/apt/sources.list.d/claude-code.list \
 && apt-get update -q && apt-get install -y -q claude-code && rm -rf /var/lib/apt/lists/*
# The same number as your user, so that shared folders belong to both
ARG UID=1000
RUN useradd --create-home --uid $UID --shell /bin/bash claude
ENV LANG=C.UTF-8
USER claude
WORKDIR /home/claude
CMD ["sleep", "infinity"]
