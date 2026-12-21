FROM alpine:3.23

RUN apk add --no-cache openssh-server openssh-keygen openssh-client-common \
    && addgroup -g 20001 freight \
    && adduser -D -H -u 20001 -G freight -h /uploads -s /sbin/nologin freight \
    && passwd -d freight \
    && mkdir -p /run/sshd /srv/sftp/uploads /var/lib/sftp-host /etc/sftp-authorized-keys

COPY sshd_config /etc/ssh/sshd_config

CMD ["/bin/sh", "-ec", "test -f /var/lib/sftp-host/ssh_host_ed25519_key || ssh-keygen -q -t ed25519 -N '' -f /var/lib/sftp-host/ssh_host_ed25519_key; exec /usr/sbin/sshd -D -e"]
