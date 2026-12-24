#!/usr/bin/env bash
# Sourced by the installer after the HTTP site has been enabled.
configure_astroapp_tls() {
    local tls_dir=/etc/astroapp/tls addresses san name
    install -d -m 0755 "$tls_dir"
    addresses=$(ip -4 -o addr show scope global | awk '{sub(/\/.*/, "", $4); print $4}' | sort -u)
    name=$(hostname -s)
    san="DNS:localhost,IP:127.0.0.1,IP:10.42.0.1"
    if [[ "$name" =~ ^[a-zA-Z0-9-]+$ ]]; then san+=",DNS:$name,DNS:$name.local"; fi
    while IFS= read -r address; do
        if [[ -n "$address" && "$address" != 10.42.0.1 ]]; then san+=",IP:$address"; fi
    done <<< "$addresses"
    if [[ ! -s "$tls_dir/local-ca.key" || ! -s "$tls_dir/local-ca.crt" ]]; then
        (umask 077; openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 3650 \
            -subj "/CN=AstroApp Local CA" -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
            -addext 'keyUsage=critical,keyCertSign,cRLSign' -keyout "$tls_dir/local-ca.key" -out "$tls_dir/local-ca.crt")
        chmod 0644 "$tls_dir/local-ca.crt"
    fi
    if [[ ! -s "$tls_dir/server.key" || ! -s "$tls_dir/server.crt" || "${ASTROAPP_RENEW_TLS:-0}" == 1 ]] ||
        ! openssl x509 -in "$tls_dir/server.crt" -checkend 2592000 -noout >/dev/null ||
        [[ "$(cat "$tls_dir/server.san" 2>/dev/null)" != "$san" ]]; then
        (umask 077
         openssl req -new -newkey rsa:2048 -nodes -subj "/CN=AstroApp" -keyout "$tls_dir/server.key" -out "$tls_dir/server.csr"
         printf 'subjectAltName=%s\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n' "$san" > "$tls_dir/server.ext"
         openssl x509 -req -in "$tls_dir/server.csr" -CA "$tls_dir/local-ca.crt" -CAkey "$tls_dir/local-ca.key" \
            -CAcreateserial -sha256 -days 397 -extfile "$tls_dir/server.ext" -out "$tls_dir/server.crt"
         printf '%s\n' "$san" > "$tls_dir/server.san"
        )
    fi
    install -m 0644 packaging/astroapp-https.nginx /etc/nginx/sites-available/astroapp-https
    ln -sfn /etc/nginx/sites-available/astroapp-https /etc/nginx/sites-enabled/astroapp-https
}
