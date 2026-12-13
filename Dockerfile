FROM docker.io/library/python:3.13-slim-trixie AS builder

WORKDIR /src
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

RUN rm -rf /usr/local/lib/python3.13/site-packages/pip /usr/local/lib/python3.13/site-packages/pip-*.dist-info     /usr/local/lib/python3.13/site-packages/setuptools /usr/local/lib/python3.13/site-packages/setuptools-*.dist-info     /usr/local/lib/python3.13/site-packages/pkg_resources /usr/local/lib/python3.13/site-packages/wheel     /usr/local/lib/python3.13/site-packages/wheel-*.dist-info /usr/local/lib/python3.13/ensurepip/_bundled/*.whl  && find /usr/local/lib/python3.13 /install/lib/python3.13/site-packages -type d -name __pycache__ -prune -exec rm -rf {} +  && rm -rf /usr/local/lib/python3.13/test /usr/local/lib/python3.13/idlelib /usr/local/lib/python3.13/tkinter /usr/local/lib/python3.13/turtledemo /usr/local/lib/python3.13/ensurepip  && find /install/lib/python3.13/site-packages -type d \( -name tests -o -name test -o -name docs -o -name examples \) -prune -exec rm -rf {} +
COPY . .
RUN mkdir -p /data \
 && chmod -R a+rX /src \
 && mkdir -p /libs && for b in /usr/local/bin/python3.13 ; do ldd "$b" 2>/dev/null | awk '/=> \// {print $3}'; done > /tmp/libs.txt && find /usr/local/lib/python3.13/lib-dynload /install -name '*.so' ! -name '_tkinter*.so' -exec ldd {} + 2>/dev/null | awk '/=> \// {print $3}' >> /tmp/libs.txt && sort -u /tmp/libs.txt | while read -r lib; do real=$(readlink -f "$lib"); dest="$(dirname "$real")/$(basename "$lib")"; mkdir -p "/libs$(dirname "$dest")"; cp "$real" "/libs$dest" 2>/dev/null || true; done

FROM gcr.io/distroless/cc-debian13:nonroot

COPY --from=builder /libs/ /
COPY --from=builder /usr/local/bin/python3.13 /usr/local/bin/python3.13

COPY --from=builder /usr/local/lib/python3.13 /usr/local/lib/python3.13
COPY --from=builder /install/lib/python3.13/site-packages /usr/local/lib/python3.13/site-packages
COPY --chown=1000:100 --from=builder /data /data
COPY --from=builder /src /app

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/bin:/usr/bin:/bin
ENV DB_PATH=/data/brain_v2.db \
    LOG_FILE=/data/bot.log
# uid 1000 with keep-id keeps bind mounts owned by the account
USER 1000:100
VOLUME ["/data"]
ENTRYPOINT ["/usr/local/bin/python3.13", "/app/main.py"]
