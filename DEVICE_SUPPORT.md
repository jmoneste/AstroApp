# Currently supported equipment

AstroApp uses local **INDI** drivers for the current WebApp. Ubuntu owns USB and serial access. Connect a physical device through one driver at a time. “Integrated” below means AstroApp includes a driver path and controls for reported capabilities. Model and firmware behavior still depend on the installed driver and the exact equipment.

## Mounts

| Family | Executable | What AstroApp uses | Validation |
| --- | --- | --- | --- |
| OnStep and OnStepX controllers | `indi_lx200_OnStep` | Serial GoTo, slew/stop, tracking, pier-side reading, timed guide pulses, supported park/home | Live OnStep mini-PC tests exercised connection, manual motions, GoTo, tracking and rate changes, and guide pulses. Full unattended calibration and flip coverage varies by firmware. |
| JUWEI-17 with a supported OnStep-family controller | `indi_lx200_OnStep` | Same interface as above, subject to actual controller and firmware | Verify the exact controller, baud rate and which functions it reports. |
| ZWO AM series using the compatible AM5 driver | `indi_lx200am5` | Serial mount control, tracking and guiding as reported | AM5 is the upstream driver target. Check exact AM-series variant and firmware before assuming equivalent behavior. |
| Sky-Watcher mounts supported by EQMOD, including EQ6-R Pro in a compatible direct-control setup | `indi_eqmod_telescope` | Direct motor-controller communication with automatic detection at 115200 baud (direct USB) or 9600 baud (EQMOD cable) | EQ6-R Pro direct USB connection verified on the mini PC at 115200 baud. The 9600 baud detection path has automated test coverage. |
| Celestron AVX | — | Outside the currently packaged local driver set | Treat as unsupported by this deployment path. |

Use persistent USB serial paths and confirm the handshake. Identical generic adapters may need one-time identification by USB socket. Configure mechanical travel limits in the controller before testing movement. OnStep’s standard shared pulse-guide choices in this integration are 0.25×, 0.5× and 1×. Mount tracking modes and slewing speeds depend on the driver.

## Imaging and guide cameras

| Family | Executable | Notes |
| --- | --- | --- |
| ZWO ASI | `indi_asi_ccd` | The vendor SDK driver enumerates connected supported models. Inventory includes ASI2600MC Pro, ASI533MC Pro, ASI294MC/MM Pro, ASI715MC, ASI174MM and ASI120MM Mini. Real mini-PC acquisition has included multiple ASI cameras. Verify camera controls and acquisition separately for your exact model. |
| Player One Astronomy | `indi_playerone_ccd` | Vendor SDK path for supported cameras. Poseidon and Xena family devices were used during mini-PC testing. Model-specific cooling, shutter and sensor behaviors still need verification. |
| ToupTek and SDK-supported rebrands | `indi_toupcam_ccd` | Driver integration, with coverage determined by the installed SDK. Confirm device detection and exposure on your exact rebrand and firmware. |
| SVBONY | `indi_svbony_ccd`, `indi_svbonycam_ccd` | The installed SDK variants determine model coverage. Use the driver that enumerates the camera. |
| QHYCCD | `indi_qhy_ccd` | Requires the compatible QHY SDK and firmware shipped through INDI packaging. |
| Canon, Nikon and Sony tethered cameras | `indi_canon_ccd`, `indi_nikon_ccd`, `indi_sony_ccd` | Main-camera slot only, single-camera mode. Exposure, Bulb and ISO depend on the model. See the [supported DSLR catalog](catalogs/dslr-cameras.json) and its intersection with the installed libgphoto2 support list shown in Help. |

For dedicated cameras, AstroApp uses reported capabilities for gain, offset, binning, cooling, sensor characteristics and exposure cancellation. It receives scientific FITS frames from INDI; JPEG previews are separate. For guiding, select a distinct camera. Give identical cameras distinct persistent INDI names and verify the assignment after unplugging or swapping hardware.

For DSLR and mirrorless use, select manual exposure, Bulb when required, full-size RAW, and disable settings that interfere with tethering, including sleep and Wi-Fi. Configure the body before connecting and verify it can return a full frame at the desired exposure. Large RAW transfers can increase download and solve time.

## Accessories

| Equipment | Executable | Controls AstroApp uses |
| --- | --- | --- |
| ZWO EAF | `indi_asi_focuser` | Position, manual steps, autofocus, hardware travel-limit configuration and temperature when supported. |
| Gemini EAF Pro via MyFocuserPro2-compatible controller | `indi_myfocuserpro2_focus` | Serial focuser position and supported telemetry. Verify exact firmware and port. |
| ZWO EFW | `indi_asi_wheel` | Slot selection and names, saved focus offsets and per-filter centering settings. |
| Player One Phoenix EFW | `indi_playerone_wheel` | Wheel SDK support as enumerated by the driver. Installer can provide the packaged hotplug-compatible variant on the target host. |
| ToupTek EFW | `indi_toupcam_wheel` | SDK wheel path, model coverage depends on SDK. |
| ZWO CAA | `indi_asi_rotator` | Mechanical rotator angle, with camera-angle verification via a new solve when requested. |
| Terrans PowerBoxGo V2 | `indi_terrans_powerboxgo_v2` | USB serial. Switched channels, supported telemetry and the restore setting where reported. Live connection and outlet/voltage readback verified. |
| WandererBox Pro V3 | `indi_wandererbox_pro_v3` | USB serial. Switched DC outlet pairs and USB groups, input voltage and total current where reported. |

Device-specific udev rules and the `dialout`/USB permissions are part of the installer. The current automatic INDI package path is Ubuntu 26.04 on amd64/arm64. The driver packages and vendor SDK must support the selected architecture. Live validation is focused on the Ubuntu mini PC and the hardware actually exercised there.

A listed optical item in Equipment Database supplies specifications for calculations. It does not enable a hardware driver. For a new model, bring its driver name, INDI version, OS and CPU architecture to a compatibility report. [Contributor guidance](CONTRIBUTING.md) · [INDI third-party driver sources](https://github.com/indilib/indi-3rdparty)
