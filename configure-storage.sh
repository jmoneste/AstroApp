#!/usr/bin/env bash
set -euo pipefail
if (( EUID == 0 )) && (( $# == 2 )) && [[ "$1" == --mount-usb ]]; then
    uuid=$2
    [[ "$uuid" =~ ^[A-Fa-f0-9-]+$ ]] || { echo "Enter the filesystem UUID from lsblk -f." >&2; exit 2; }
    device="/dev/disk/by-uuid/$uuid"
    [[ -b "$device" ]] || { echo "No block device has that UUID." >&2; exit 2; }
    if ! udevadm info --query=property --name="$device" | grep -qx 'ID_BUS=usb'; then
        echo "The selected filesystem is not on a USB device." >&2
        exit 2
    fi
    if findmnt --source "$(realpath -- "$device")" >/dev/null; then
        echo "This drive is already mounted. Unmount it after any writes finish, then run this command again." >&2
        exit 2
    fi
    target="/mnt/astroapp-$uuid"
    install -d -m 0755 "$target"
    filesystem=$(blkid -s TYPE -o value "$device")
    case "$filesystem" in
        vfat|exfat|ntfs)
            group=$(getent group astroimages | cut -d: -f3)
            mount -o "nosuid,nodev,noexec,uid=$(id -u astroapp),gid=$group,dmask=0000,fmask=0111" "$device" "$target"
            ;;
        ext4|ext3|xfs|btrfs)
            mount -o nosuid,nodev,noexec "$device" "$target"
            bash "$0" "$target"
            ;;
        *) echo "Set permissions and mount options for $filesystem manually." >&2; exit 2 ;;
    esac
    runuser -u astroapp -- test -w "$target"
    printf 'Select %s in Settings → Image storage.\n' "$target"
    exit
fi
if (( EUID != 0 )) || (( $# != 1 )); then
    echo "Usage: sudo bash ./configure-storage.sh /absolute/existing/capture-directory" >&2
    echo "   or: sudo bash ./configure-storage.sh --mount-usb UUID" >&2
    exit 2
fi
folder=$(realpath -e -- "$1")
case "$folder" in
    /home/*/*|/srv/*|/mnt/*|/media/*|/run/media/*) ;;
    *) echo "Choose an existing capture folder under /home, /srv, /mnt, /media or /run/media." >&2; exit 2 ;;
esac
[[ -d "$folder" ]]
if ! setfacl -m u:astroapp:rwx -- "$folder"; then
    echo "This filesystem may require mount options. For exFAT, FAT or NTFS, mount under /mnt with uid=$(id -u astroapp),gid=$(getent group astroimages | cut -d: -f3),umask=0007." >&2
    exit 1
fi
parent=$(dirname -- "$folder")
while [[ "$parent" != / ]]; do
    if ! runuser -u astroapp -- test -x "$parent"; then setfacl -m u:astroapp:--x -- "$parent"; fi
    parent=$(dirname -- "$parent")
done
setfacl -m d:g:astroimages:rwx -- "$folder"
runuser -u astroapp -- test -w "$folder"
printf 'Select %s in Settings → Image storage.\n' "$folder"
