# yt-dlp and the JavaScript runtime it needs, nothing else. The newest release at build time:
# old ones break regularly, and then `youtube.py build` makes the image afresh.
FROM node:24-slim
ARG TARGETARCH
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
RUN case "$TARGETARCH" in \
      arm64) asset=yt-dlp_linux_aarch64 ;; \
      *)     asset=yt-dlp_linux ;; \
    esac \
 && curl -fsSL -o /usr/local/bin/yt-dlp "https://github.com/yt-dlp/yt-dlp/releases/latest/download/$asset" \
 && chmod +x /usr/local/bin/yt-dlp \
 && yt-dlp --version \
 && printf -- '--js-runtimes node\n' > /etc/yt-dlp.conf
ENTRYPOINT ["yt-dlp"]
