# Install AstroApp on an Ubuntu mini PC

## Requirements

- A booted Ubuntu Server system with **systemd**, an administrative account with sudo, USB ports for the equipment and an SSD sized for your expected FITS archive.
- An **amd64** or **arm64** system. The installer’s automatic complete INDI package path targets **Ubuntu 26.04** on these architectures. Other Ubuntu releases can run AstroApp with the complete compatible driver set installed first. Check every executable in the [device list](DEVICE_SUPPORT.md) before installing on a different Ubuntu release. The full physical workflow is being tested on a mini PC. Driver availability and physical validation are distinct.
- LAN access from the phone, tablet or laptop. Use WiFi/Ethernet for initial setup where practical. Reserve the server address in your router’s DHCP settings so bookmarks and local certificates stay useful.
- Internet during first installation for Ubuntu packages, Python packages and frontend build dependencies. Routine acquisition, native guiding and solving with downloaded indexes work locally. Optional DSS imagery, comet ephemeris updates and forecasts need internet. The N.I.N.A. cache is a separate download.
- Building from this checkout requires **Node.js 18 or newer** and npm. An archive with a built `frontend/dist` can skip the Node build. The installer uses system Python 3.12 or 3.13 where suitable, or provisions a local Python 3.12 environment.
- Plan storage for raw frames and JPEGs. The default minimum free space before scientific acquisition is 20 GB. A wide field or three cameras can consume substantially more. Measure the size of one real FITS from each camera, multiply by planned frame counts and leave space for calibration data and previews.

## 1. Prepare Ubuntu and obtain the source

On a fresh Ubuntu Server installation, log in locally or over authorized SSH and bring Ubuntu packages up to date.

```bash
sudo apt update
sudo apt upgrade
sudo apt install git
ip -4 addr
```

Clone the repository with an authorized GitHub account. If the repository is private, use GitHub CLI authentication or an existing authenticated Git setup.

```bash
git clone https://github.com/jmoneste/AstroApp.git
cd AstroApp
```

Connect the mini PC to your trusted LAN. Attach and power the equipment before running the first discovery in AstroApp. Use one control application and one driver owner per physical USB or serial device.

## 2. Run the installer

```bash
sudo bash ./install.sh
```

Use an interactive terminal to enter the first administrator password. The installer configures the unprivileged service account, creates the database, builds or installs the frontend, installs Astrometry.net and standard Tycho-2 indexes, sets up local INDI, provisions NGINX and enables the systemd services. It prints an actual LAN URL.

For GPS support, attach a compatible receiver and install the optional gpsd packages:

```bash
sudo ASTROAPP_INSTALL_GPS=1 bash ./install.sh
```

If you already manage the same localhost INDI service and its drivers, `ASTROAPP_INSTALL_LOCAL_DRIVERS=0` skips AstroApp's managed driver setup. An idle external INDI service must use the local endpoint expected by the app. Drivers without camera hardware, incompatible glibc packages and an already occupied INDI port each require separate diagnosis. On releases without the complete package set, use compatible upstream builds or select a supported Ubuntu release rather than forcing packages from another Ubuntu suite. [INDI Ubuntu packages](https://indilib.org/download/ubuntu.html)

## Installation permissions

Run the installer in an interactive terminal. Root access is needed for packages, service accounts, NGINX, systemd and device rules. Without it, installation stops. AstroApp itself runs under the unprivileged `astroapp` account.

The installer asks you to allow or deny each optional permission.

| Permission | If denied |
| --- | --- |
| Local INDI drivers and hardware access | The bundled local equipment service cannot connect cameras, mounts or accessories. |
| Prepare selected capture folders | AstroApp cannot change permissions on a custom folder. Folders already writable by `astroapp` remain usable. |
| USB automount and safe eject | USB drives need manual mounting and unmounting. The in-app eject button fails. A manually mounted drive can be used if `astroapp` can write to it. |
| Server shutdown and restart | In-app power actions and a plan's shutdown task fail. Use Ubuntu's system controls. |
| Wi-Fi and hotspot service | In-app network switching and automatic hotspot are unavailable. Ubuntu's existing network connection continues to work. |

Choices are stored in `/etc/astroapp/install-permissions.conf` and reused on updates. Edit the file as root and rerun the installer to change them. Removing an automount rule does not unmount a drive already in use. Denying a service on a previously configured system does not remove all operating-system packages or other independently configured permissions.

For unattended installation, explicitly set all five choices to `1` (allow) or `0` (deny) through `ASTROAPP_INSTALL_LOCAL_DRIVERS`, `ASTROAPP_PERMISSION_STORAGE`, `ASTROAPP_PERMISSION_USB`, `ASTROAPP_PERMISSION_POWER` and `ASTROAPP_INSTALL_NETWORK`. First-time administrator setup still requires an interactive terminal. Device access also depends on the installed driver's own USB rules and the permissions of its serial or USB device.

## APT package installation and updates

The repository contains a Debian package builder and a GitHub Actions workflow that publishes a signed APT repository to GitHub Pages whenever a release is published. Before the first publication, the maintainer must create the archive signing key, store its private key and passphrase as GitHub Actions secrets, and set **Settings → Pages → Build and deployment → Source** to **GitHub Actions**. These are one-time repository setup steps. Until the workflow has successfully deployed, use the source checkout instructions above.

### Maintainer: configure and publish the APT repository

Run this on a trusted development computer with GnuPG and GitHub CLI installed. The script creates the public key tracked in the repository and keeps the encrypted private export and passphrase in a mode-0700 directory under your home folder. Keep both private files; do not add them to Git.

The initial RC1 archive key fingerprint is `7E6A08A274506FD45B481C5D68AC92E184991B3D`. The published key and fingerprint should be checked before adding it to a client.

```bash
bash packaging/create-apt-signing-key.sh
git add packaging/astroapp-archive-key.asc
```

Authenticate the GitHub CLI if needed, then upload the protected files as Actions secrets. The command reads them from disk and does not print their contents:

```bash
gh auth login
gh secret set ASTROAPP_APT_SIGNING_KEY -R jmoneste/AstroApp \
  < "$HOME/.local/share/astroapp/apt-signing/private.asc"
gh secret set ASTROAPP_APT_SIGNING_PASSPHRASE -R jmoneste/AstroApp \
  < "$HOME/.local/share/astroapp/apt-signing/passphrase"
```

Commit and push the public key and APT workflow using a GitHub-verified signed commit. In the repository, set Pages to deploy from **GitHub Actions**. Then run **Actions → Publish signed AstroApp APT repository → Run workflow** on `main` for the existing release. Check that the workflow completed and that the site contains `dists/stable/InRelease` before installing from APT. Later published releases trigger the same workflow automatically.

### Install on a new Ubuntu server

After the workflow has published the repository, run:

```bash
sudo install -d -m 0755 /etc/apt/keyrings
curl -fsSL https://jmoneste.github.io/AstroApp/astroapp-archive-key.asc \
  | sudo tee /etc/apt/keyrings/astroapp-archive-key.asc >/dev/null
gpg --show-keys --with-fingerprint /etc/apt/keyrings/astroapp-archive-key.asc
echo 'deb [signed-by=/etc/apt/keyrings/astroapp-archive-key.asc] https://jmoneste.github.io/AstroApp stable main' \
  | sudo tee /etc/apt/sources.list.d/astroapp.list >/dev/null
sudo apt update
sudo apt install astroapp
sudo astroapp-install
```

The first package install stages the application source and installer. `sudo astroapp-install` then asks which equipment access, storage, USB, power and network permissions to allow, and prompts for first administrator setup. A denied permission leaves the corresponding optional feature unavailable; the permission table above describes each effect.

On a machine already configured with AstroApp, `sudo apt update && sudo apt upgrade` installs a newer `astroapp` package and runs the existing transactional installer using saved permission choices. It preserves `/etc/astroapp`, the database, profiles, image files and prior working release if the new service fails its health check. To upgrade only AstroApp, use `sudo apt install --only-upgrade astroapp`.

Git commit signatures prove who signed source commits. APT verifies the separately signed `InRelease` metadata using the archive public key installed above. Both checks are required for their respective purpose.

If GitHub Pages or the signing-key secrets are unavailable, update from a checkout instead: run `git pull --ff-only`, then `sudo bash ./update.sh`. That script backs up the database and settings before installation.

## 3. Open the WebApp

1. On a client connected to the same LAN, open the printed HTTP URL, such as `http://SERVER-IP/`.
2. Sign in as `admin` with the password entered during installation.
3. If you use the default HTTPS setup, copy **only** `/etc/astroapp/tls/local-ca.crt` from the server through a trusted channel and trust it on each browser device. Open the printed HTTPS URL. Keep the CA private key on the server. If the IP changes, regenerate the certificate through the installer and check the printed endpoints.
4. Create viewer or operator accounts in **Settings** where appropriate. Keep INDI and internal API ports on loopback, and use a VPN for off-LAN access. Leave router port forwarding disabled.
5. Open **Diagnostics** and check available storage, driver service, solver and indexes.

From Ubuntu, check the status if first access fails:

```bash
sudo systemctl status astroapp astroapp-indi nginx --no-pager
sudo nginx -t
sudo journalctl -u astroapp -u astroapp-indi -n 100 --no-pager
lsusb
ls -l /dev/serial/by-id /dev/serial/by-path
```

## 4. Configure the first rig

1. In **Profile management**, open **Driver connection and diagnostics → Refresh local devices**. If a generic adapter is unidentified, use the serial identification form and check the controller’s driver and baud rate.
2. Assign the camera and mount in their submenus. Assign the guide camera, EAF, CAA, EFW and powerbox if attached. Connect and verify the readings. Plug identical cameras into consistent ports and ensure the drivers give each a distinct identity.
3. Import the optional inventory in **Equipment Database** or enter your models. Under **Profile management → Profiles**, choose a telescope or lens and optional guide scope. Create the profile with the site and minimum altitude.
4. Take one image in **Preview**. Verify camera temperature and the default or custom capture storage independently before starting a permanent acquisition.
5. In **Plate Solving**, set a suitable GoTo/Center exposure and gain. Confirm index coverage for your field. Small fields can require additional local indexes. Use a saved test frame to confirm the solver works before automating centering.
6. Confirm mount clearance, firmware travel limits, tracking and pier-side reporting before commanding motion. Set up guiding using a separate camera and verify a calibration. Start with a short attended plan and test cancellation. Repeat with all cameras before leaving a Side by Side plan unattended.

For detailed operating steps use [Help or the operator manual](frontend/src/manual.md).

## Wi-Fi, hotspot and changing networks

The installer adds NetworkManager and the `astroapp-network` service. On Ubuntu Server, NetworkManager controls Wi-Fi only, so a wired connection keeps its existing settings. Use `ASTROAPP_INSTALL_NETWORK=0` to skip this part.

If you joined Wi-Fi while installing Ubuntu, netplan controls the adapter. The installer skips this part while Wi-Fi is the only connection, because the change could cut your access. Connect a network cable, run the installer again, then hand Wi-Fi to NetworkManager by adding one line under `wifis:` in the file in `/etc/netplan/`:

```yaml
network:
  version: 2
  wifis:
    renderer: NetworkManager
    wlan0:            # keep your existing adapter name and settings
      dhcp4: true
```

Run `sudo netplan try`. It restores the old settings unless you confirm within two minutes.

Before relying on the hotspot in the field, test it at home: open **Settings → Network → Start hotspot now**, join it from your phone and open `http://10.42.0.1/`. The Wi-Fi adapter must support access point mode. If a firewall such as UFW is enabled, allow DHCP, DNS and HTTP on the Wi-Fi adapter.

Check the service with `sudo journalctl -u astroapp-network -n 50`.

## Automatic backups, certificates and remote access

The installer adds two timers. `astroapp-backup.timer` saves the database and settings to `/var/backups/astroapp` every day at noon and keeps 14 copies. `astroapp-certificate.timer` renews the HTTPS certificate 45 days before it expires. Check them with `systemctl list-timers 'astroapp*'`. Backups contain private keys and are readable by root only. Images are not included.

Phone alerts use a private ntfy server on port 2586 that needs no internet after installation. The installer adds it from the official ntfy package repository. To add or repair it alone, run `sudo bash ./install-alerts.sh`. To leave it out, install with `sudo env ASTROAPP_INSTALL_ALERTS=0 bash ./install.sh`. Its settings are in `/etc/astroapp/alerts.yml`. Do not forward this port on your router.

For private access from anywhere, install Tailscale with `sudo bash ./install-vpn.sh`, then open **Settings → Remote access**. To include it during installation, use `sudo env ASTROAPP_INSTALL_VPN=1 bash ./install.sh`.

## Optional offline N.I.N.A. sky cache

Use the entire-sky cache if you observe across both hemispheres. N.I.N.A. lists the download under **Misc → Offline Sky Map Cache (3.3 GB)**. The Northern Sky archive only covers down to around −17° declination. The cache contains survey imagery and is separate from AstroApp and the Astrometry.net indexes. [Official N.I.N.A. downloads](https://nighttime-imaging.eu/download/)

1. Download **Offline Sky Map Cache** on a computer with adequate disk space. Extract the entire archive, including the manifest and its JPEG tiles. N.I.N.A. itself is unnecessary on Ubuntu. If you already have the cache, use the directory that contains its manifest.
2. Transfer the extracted directory to the mini PC using SCP, rsync or a USB disk. Keep its contents and relative filenames together. Use a permanent, service-readable path such as `/srv/astroapp/nina-cache/FramingAssistantCache`. Allow several additional gigabytes for extraction and avoid placing the cache on the capture SSD if space is tight.
3. Locate the exact directory containing `CacheInfo.xml`. A cache with one more nested `FramingAssistantCache` directory should be pointed at the inner folder. For example:

   ```bash
   find /srv/astroapp/nina-cache -name CacheInfo.xml -print
   sudo -u astroapp test -r /srv/astroapp/nina-cache/FramingAssistantCache/CacheInfo.xml
   ```

4. In AstroApp, open **Settings → Offline sky cache**, paste the Ubuntu folder path, and select **Save cache folder**. Verify the indexed tile count is greater than zero. If it is zero, check the path, the JPEG tiles and read/traverse permissions for the `astroapp` service account.
5. In **Framing and Mosaic** or **Target Visibility**, choose **Offline** as the survey source and test several targets before leaving internet coverage. Coordinates and catalog search come from AstroApp separately. Select **DSS** when you want the online survey.

## Storage, updates and backups

| Item | Default |
| --- | --- |
| Release directory | `/opt/astroapp/current` points to the installed release |
| Environment settings | `/etc/astroapp/astroapp.env` |
| SQLite | `/var/lib/astroapp/database/astroapp.sqlite3` |
| FITS archive | `/srv/astroapp/images/<target>/<UTC date>/<frame type>/` |
| JPEG previews | `/srv/astroapp/previews` |
| Local HTTPS CA certificate | `/etc/astroapp/tls/local-ca.crt` |
| Logs | `journalctl -u astroapp -u astroapp-indi` |

Under **Settings → Image storage**, choose an existing writable Ubuntu folder. AstroApp prepares an **Astro Captures** subdirectory for custom storage. Log out and back in after the installer adds your Linux user to the `astroimages` group. For removable media, verify its capacity and use safe eject after transfers. Earlier files remain in their original image roots.

Update from your checkout between sessions:

```bash
git pull
sudo bash ./update.sh
```

Create an extra backup of the database and settings in a path that does not already exist. Back up image folders separately.

```bash
sudo bash ./backup.sh /var/tmp/astroapp-backup.tar.gz
```

Restoring a database replaces the active records and signs users out. Confirm the backup and image paths before running:

```bash
sudo bash ./restore.sh /var/tmp/astroapp-backup.tar.gz --replace-database
```

For a support package, use **Diagnostics → Enable tracing**, reproduce the issue, then **Collect logs and stop**. The local `diagnostics.sh` can also report service information. Review diagnostics for identifiers or paths before sharing. `uninstall.sh` disables the managed services while preserving releases, configuration, the database and images.

### Narrow-field plate solving

The installer downloads and verifies the 32 MB JPL DE440s ephemeris for accurate offline planetary, lunar and solar positions.

For long focal lengths or small sensors, install the optional all-sky Gaia DR2/Tycho-2 indexes. The default add-on installs scales 5202–5206 and downloads several gigabytes. Run it once while online. The solver uses the local files afterward.

```bash
sudo bash install-narrow-indexes.sh
```

On a fresh install, use `sudo env ASTROAPP_INSTALL_NARROW_INDEXES=1 bash install.sh` to include them. For particularly small fields, `sudo bash install-narrow-indexes.sh 02` adds the finer 5202 scale.
