#!/usr/bin/env bash

install_astroapp_guiding_packages() {
    local codename=$1 architecture=$2 fingerprint key_dir actual
    fingerprint=DAE27FFB13432BED41181735E3DBD5D75CFABF12
    if ! curl -fsSL --max-time 15 "https://ppa.launchpadcontent.net/pch/phd2/ubuntu/dists/$codename/main/binary-$architecture/Packages.gz" |
        gzip -dc | awk '/^Package: phd2$/ { found=1 } END { exit !found }'; then
        echo "The PHD2 PPA has no reachable package for $codename/$architecture." >&2
        return 1
    fi
    apt-get install -y gnupg xvfb xauth
    key_dir=$(mktemp -d)
    (
        trap 'rm -rf "$key_dir"' EXIT
        curl -fsSL --max-time 20 "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x$fingerprint" -o "$key_dir/phd2.asc"
        actual=$(gpg --batch --with-colons --show-keys "$key_dir/phd2.asc" |
            awk -F: '$1=="pub" { pub++ } $1=="fpr" && !fpr { fpr=$10 } END { if(pub==1) print fpr }')
        if [[ "$actual" != "$fingerprint" ]]; then
            echo "Unexpected signing key for the PHD2 PPA." >&2
            exit 1
        fi
        install -d -m 0755 /etc/apt/keyrings
        install -m 0644 "$key_dir/phd2.asc" /etc/apt/keyrings/astroapp-phd2.asc
        printf 'deb [arch=%s signed-by=/etc/apt/keyrings/astroapp-phd2.asc] https://ppa.launchpadcontent.net/pch/phd2/ubuntu %s main\n' \
            "$architecture" "$codename" > /etc/apt/sources.list.d/astroapp-phd2.list
        apt-get update
        apt-get install -y phd2 phdlogview
    )
}
