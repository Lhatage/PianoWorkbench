FROM python:3.12-slim-bookworm AS cli
ARG TARGETARCH=amd64
WORKDIR /tmp/zhihu
RUN case "$TARGETARCH" in \
      amd64) digest=969e433d42cd6c6132628da417a335d6590f54703932621911532893b18bbcaa ;; \
      arm64) digest=04e22658af16356039afe3dadc2fa6e9d565e3fe69a202a5cacd123644a3d9f6 ;; \
      *) echo "Unsupported architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac && \
    python -c 'import sys,urllib.request; urllib.request.urlretrieve(sys.argv[1], "zhihu.tar.gz")' "https://developer-cdn.zhihu.com/zhihu-cli/releases/stable/cli/0.7.0/zhihu-cli-0.7.0-linux-${TARGETARCH}.tar.gz" && \
    echo "$digest  zhihu.tar.gz" | sha256sum -c - && \
    tar -xzf zhihu.tar.gz && \
    exe="$(find . -type f -name zhihu-cli)" && test -n "$exe" && \
    install -m 0755 "$exe" /usr/local/bin/zhihu-cli && \
    zhihu-cli version

FROM python:3.12-slim-bookworm
ENV HOST=0.0.0.0 PORT=9000 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    ZHIHU_OAUTH_APP_ID=1412 ZHIHU_CLI_BIN=/usr/local/bin/zhihu-cli HOME=/tmp
WORKDIR /app
COPY --from=cli /usr/local/bin/zhihu-cli /usr/local/bin/zhihu-cli
COPY zhihu_web.py zhihu_gateway.py ./
COPY zhihu_static ./zhihu_static
USER 65532:65532
EXPOSE 9000
CMD ["python", "-m", "zhihu_web"]
