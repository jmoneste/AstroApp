> Historical driver investigation and previous releases. See the [current device support matrix](DEVICE_SUPPORT.md) for the local INDI WebApp.

# Linux driver investigation

None of the hardware below has been validated with the new server. The current web code does not yet connect or control devices via INDI or native SDKs. Driver selection and device ownership remain to be implemented. Listing a driver repository is not a claim that every model, firmware, Debian release or CPU architecture works.

| Equipment | Candidate | Evidence and remaining work |
|---|---|---|
| ZWO AM5 | Alpaca or INDI mount driver | Exact firmware, transport and Linux driver compatibility unverified. |
| Sky-Watcher EQ6-R Pro | INDI EQMod | [INDI EQMod source](https://github.com/indilib/indi-3rdparty/tree/master/indi-eqmod); test the actual USB/serial mode and firmware. |
| Celestron AVX | INDI Celestron drivers | [INDI driver catalog](https://github.com/indilib/indi/blob/master/drivers.xml); verify transport and exact driver. |
| OnStep/OnStepX; JUWEI-17 | INDI LX200 OnStep | [INDI driver catalog](https://github.com/indilib/indi/blob/master/drivers.xml) lists Juwei 17 under OnStep; verify firmware. |
| ZWO ASI2600MC Pro, ASI533MC Pro, ASI294MC/MM Pro, ASI174MM, ASI120MM Mini, ASI715MC | INDI ASI, or compatible Alpaca driver | [INDI ASI driver](https://github.com/indilib/indi-3rdparty/tree/master/indi-asi) uses ZWO SDK; model and SDK-architecture support unverified here. |
| Player One Poseidon C, Apollo M Mini, Xena | INDI Player One or compatible Alpaca driver | [INDI Player One driver](https://github.com/indilib/indi-3rdparty/tree/master/indi-playerone) exists; exact model/SDK and architecture support unverified here. |
| ZWO EAF and EFW | INDI ASI or Alpaca | [INDI ASI sources](https://github.com/indilib/indi-3rdparty/tree/master/indi-asi); physical control unverified. |

Alpyca is an Alpaca **client**, not a hardware server. AlpycaDevice is a server-side toolkit requiring actual driver implementations. AlpacaPi is a candidate Alpaca server with optional SDK-based drivers, but architecture coverage and exact model support need a version-specific build audit. INDI core and third-party drivers are candidates; their [repository](https://github.com/indilib/indi-3rdparty) documents separate driver builds and dependencies. INDI itself lists an Alpaca bridge, which also requires its own compatibility and safety validation. PHD2 is a separate guiding engine and must not share exclusive camera access with another driver.

No Debian x86-64 or ARM64 installation, SDK availability, driver interoperability or physical hardware tests have been performed for this web application.

## AstroApp web implementation update

The current web application connects to Alpaca servers and runs main-camera acquisition over standard endpoints. The official ASCOM simulator verifies the application path for one camera. No listed physical device has been tested with this web application. The INDI option in the installer supplies server tooling without model-specific driver provisioning.

| Equipment group | Linux driver path to evaluate | Permissions and limitations |
|---|---|---|
| AM5 | Compatible mount Alpaca server or an INDI driver for the exact AM5 firmware/transport | USB serial read/write when applicable. Verify mount coordinate convention, tracking and pier conventions separately. |
| EQ6-R Pro | INDI EQMod and a separately verified Alpaca bridge | Serial device access, preferably a stable `/dev/serial/by-id/` link. Verify direct USB versus EQDIR adapter speed. |
| AVX | INDI Celestron driver and a separately verified Alpaca bridge | Serial device access through the configured hand controller. Resolve model-specific alignment and park behavior. |
| OnStep, OnStepX, JUWEI-17 | Firmware-matched Alpaca endpoint or INDI OnStep driver and bridge | Serial access for USB. Identify the actual controller and firmware before choosing transport or mount policy. |
| ZWO main and guide cameras, EAF and EFW | Evaluate AlpacaPi build support or INDI ASI plus bridge | Vendor SDK and vendor udev rules depend on component and architecture. Verify persistent serial identities and exclusive USB ownership. |
| Player One main and guide cameras | INDI Player One driver or a verified Alpaca server that supports the exact model | Vendor SDK and permission rules by platform. Verify sensor modes and support for multiple units. |
| Rotators, panels, cover, dew, power and weather | Native compatible Alpaca server or a device-specific Linux driver and bridge | Device-specific vendor permissions. Current web controls are connection and selected readings. |

Ubuntu 24.04 is the packaging target. Python wheels resolve for both amd64 and arm64. This only establishes the application dependency path. Model-specific SDK and driver availability by release and CPU remains unverified. Consult the driver or SDK's supported release matrix and vendor udev rules before installing drivers. A physical camera should be owned by one driver and one active controller, including when PHD2 uses a separate guide camera.

## PHD2 package source

[Open PHD Guiding's Linux downloads](https://openphdguiding.org/downloads/#linux-packages) link to [Patrick Chevalley's PPA](https://launchpad.net/~pch/+archive/ubuntu/phd2). Its Ubuntu 24.04 (Noble) package indexes list `phd2` version `2.6.14.rev20251216-0ppa1~ubuntu24.04` for both amd64 and arm64 when checked on 2026-12-06. Headless startup, the AstroApp connection to PHD2's event server, guide hardware compatibility and shared-mount coordination still require validation.

## Native USB driver package

The opt-in `install-drivers.sh` builds an AlpacaPi server on Ubuntu with ZWO ASI, EAF and EFW and Player One cameras and filter wheels. AstroApp talks to the server over Alpaca on loopback. Driver build support targets amd64 and arm64, with x86-64 compilation and no-device startup exercised in development. Coverage for any particular USB model, firmware, readout mode, or firmware-specific permission behavior requires physical validation. The native package does not supply the AM5 mount or CAA rotator drivers.

The ZWO SDK versions are ASI 1.41, EAF 1.8.1 and EFW 1.8.4 from a pinned redistribution of ZWO's Linux files. Player One SDK versions are Camera 3.11.0 and Filter Wheel 1.2.3 from Player One. Camera identities are based on manufacturer and serial number; the native server reports an empty stable identity for a camera without a readable serial, which AstroApp refuses to queue. Accessory identity follows the upstream driver.

## Current local INDI backend

Starting with AstroApp 0.4, the local INDI service replaces the prior USB server and endpoint integration. The exact executable identifiers and device families are in the [current installation guide](README.md#local-hardware-setup). The Ubuntu 26.04 package indexes publish the driver set for amd64 and arm64. The amd64 packages were downloaded and checked against their published SHA-256 values. The package contents include the ASI camera, EAF, EFW and CAA drivers, the Player One camera and wheel drivers, and the INDI OnStep, ZWO AM5 and EQMOD telescope drivers. The INDI camera and wheel drivers consume the respective vendor Linux SDKs. OnStep, ZWO AM and EQMOD mount drivers speak serial controller protocols. Other AM variants and individual firmware versions still need compatibility validation. [INDI Ubuntu packages](https://indilib.org/download/ubuntu.html) · [INDI third-party drivers and SDK packages](https://github.com/indilib/indi-3rdparty) · [Player One Linux SDKs](https://www.poastro.com/service/software/) · [ZWO SDKs](https://www.zwoastro.com/software/product-sdk/).
