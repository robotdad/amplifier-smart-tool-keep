FROM debian:bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends samba \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -s /usr/sbin/nologin keepuser \
    && (echo "keeppass"; echo "keeppass") | smbpasswd -s -a keepuser \
    && mkdir -p /srv/personal \
    && chown -R keepuser:keepuser /srv/personal \
    && chmod 0775 /srv/personal

COPY smb.conf /etc/samba/smb.conf

EXPOSE 445
CMD ["smbd", "--foreground", "--no-process-group"]
