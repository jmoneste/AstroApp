# AstroApp validation status

AstroApp is under attended testing on an Ubuntu mini PC. The current installer and WebApp use local INDI and the integrated guider.

- The EQ6-R Pro connected through direct USB at 115200 baud. Terrans PowerBox Go V2 supplied live outlet states and voltage, and ZWO EAF hardware travel-limit readback was verified at 250,000 steps.
- Software validation covers coordinated capture, synchronized dithering, FITS/JPEG generation and readback, guide calibration calculations, scheduling, local solving, and hardware and transport error handling through the project's tests.
- Live OnStep checks included connection, four directions of manual motion, release and lost-heartbeat stopping, a GoTo near the calibration position, rate selection and guide pulses on both axes.
- The mini-PC trial used ZWO and Player One equipment in selected capture runs. A completed guide calibration and saved light frames are useful coverage for that rig, but a trial also showed an inter-frame settlement timeout. A later attended OnStep session completed acquisition and performed a meridian flip. A separate live test verified home arrival after a small DEC movement. Different wheel and rotator combinations, ARM64 hardware and unattended recovery scenarios require separate confirmation.
- A production build and a simulator or mocked run do not substitute for physical-device validation. See [supported equipment](DEVICE_SUPPORT.md) and [test instructions](TESTING.md).

## Video Capture

- The official INDI CCD simulator streamed raw frames to AstroApp. A fixed ROI was recovered even when the simulator sent the full sensor, and the resulting SER frame count and size were checked.
- Automated checks cover the solar acknowledgment boundary, SER pixel and timestamp layout, synthetic planetary centroids, partial illuminated-limb fitting, feature correlation, and ROI limits.
- Browser validation exercised clearing and retyping numeric settings and canceling and re-entering Solar mode. Physical mount movement, solar imaging, and maximum camera throughput require attended hardware validation.
