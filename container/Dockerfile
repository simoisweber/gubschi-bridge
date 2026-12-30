# The computer Claude lives in, with a browser. Add your own tools in another Dockerfile that starts with
#   FROM gubschi-bridge
# and name its folder as "environment" in the settings.
FROM debian:stable-slim
RUN apt-get update -q && apt-get install -y -q --no-install-recommends ca-certificates curl git socat procps \
 && curl -fsSL https://downloads.claude.ai/keys/claude-code.asc -o /etc/apt/keyrings/claude-code.asc \
 && echo "deb [signed-by=/etc/apt/keyrings/claude-code.asc] https://downloads.claude.ai/claude-code/apt/stable stable main" \
    > /etc/apt/sources.list.d/claude-code.list \
 && apt-get update -q && apt-get install -y -q claude-code && rm -rf /var/lib/apt/lists/*
# The browser, a screen for it (VNC, shown as a web page by noVNC) and Claude's tools for it
RUN apt-get update -q && apt-get install -y -q --no-install-recommends chromium tigervnc-standalone-server tigervnc-tools \
    openbox novnc websockify nodejs npm fonts-liberation fonts-noto-color-emoji \
 && npm install -g @playwright/mcp@0.0.88 && rm -rf /var/lib/apt/lists/* /root/.npm
COPY --chmod=755 start.sh /usr/local/bin/gubschi-start
# The same number as your user, so that shared folders belong to both
ARG UID=1000
RUN useradd --create-home --uid $UID --shell /bin/bash claude
ENV LANG=C.UTF-8
USER claude
WORKDIR /home/claude
CMD ["gubschi-start"]
