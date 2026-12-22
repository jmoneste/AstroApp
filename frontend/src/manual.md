# AstroApp manual

AstroApp runs on the Ubuntu mini PC at the telescope. Open its LAN address in a phone, tablet or laptop browser. The server owns the hardware and runs scheduled jobs. The browser can switch workspaces or disconnect without stopping acquisition.

## Dashboard

1. Sign in and check the free space and server status at the top of the page.
2. Use Acquisition activity to see what the server is doing. Open the workspace that started the job to see its latest exposure and controls.
3. Use **Refresh** to reload status and equipment inventory. **Cancel acquisitions** requests cancellation of running and queued acquisitions across workspaces. Confirm, then wait for each job to report its final state before starting a replacement.

Pending frames are complete only after the FITS has been stored. The progress notification below the workspace header reports active slew, solve, retry, exposure countdown and pointing error. Use **Abort plate solve** to stop a running solver. The **Preview brightness** slider changes the displayed image brightness without modifying the FITS or linear ADU measurements. **Delete all finished jobs** clears eligible queue entries. Use Image Gallery or its file browser to manage the files themselves.

## Profile management

Saved profiles and their active selection are stored on the mini PC. Opening AstroApp in a different browser restores the active profile, including device assignments, optics and saved workflow preferences. Use **Save to profile** after changing rig equipment, reducer or guide scope.

1. Attach and power your equipment. Expand **Driver connection and diagnostics** and select **Refresh local devices**. The list should contain physically detected equipment. **Read state** shows the current driver readings.
2. For a generic USB serial adapter, open **Identify a USB serial device**, select the matching driver and attached port, and set the baud rate only if your controller requires a specific value. **Verify and connect** runs the driver handshake. Keep generic adapters in their verified USB sockets. For an EQ6-R Pro, the EQMod driver automatically identifies its motor controller at 115200 baud (direct USB) or 9600 baud (EQMOD cable). To set it manually, disconnect the mount, use Read state in Driver connection and diagnostics, select the attached serial port and baud rate, then connect again.
3. Assign equipment under its device submenu. Select **Telescope or lens** and **Guide scope** from the Equipment Database. The telescope supplies focal length for framing. The guide scope supplies focal length to the guiding profile. Select an OAG from the same dropdown to use the main telescope or lens focal length automatically.
4. Choose **New profile** or **Edit profile**. Give the rig a name, enter its latitude and longitude in decimal or degrees/minutes/seconds, set elevation in metres, and enter the minimum altitude used by visibility and pointing workflows. Save when done.
5. Select a saved profile to reconnect its assigned equipment. **Connect All** verifies connections. If an assigned device is missing, AstroApp names it in a dismissible message. **Disconnect All** releases connected drivers. **Delete profile** removes the configuration after confirmation.

On LAN HTTP, **Location** can use a GPS receiver attached to Ubuntu through gpsd. To use the phone or tablet location, open AstroApp over trusted HTTPS and allow location access. Manual coordinates work on both HTTP and HTTPS. For DSLR and mirrorless preparation, open the connection guide below.

## Main camera

**Auto white balance** neutralizes color casts in the display preview and leaves the original scientific pixel values intact. **Enable anti-dew heater** appears when the camera driver provides a controllable heater. If available, the saved heater level is restored when re-enabled. Mark camera heater capability in Equipment Database.

1. Choose the connected imaging camera and press **Connect** if its driver is disconnected. Read the sensor temperature, cooler state and cooler power separately.
2. Enter the temperature setpoint using **Set temperature**. Turn cooling on or off separately and allow the sensor to stabilize before collecting matched calibration data. A setpoint is a target, while cooler power shows the current effort when supported.
3. **Gain** sets the camera's amplification. **Offset** shifts the black level away from zero. Apply changes with **Apply camera settings**. A supported tethered camera instead uses its offered **ISO** values.
4. For two or three imaging cameras on the same mount, enable **Side by Side**, enter the camera count and select a different device in each slot. Add a short label so the previews, camera selectors and rotator assignments can be identified.
5. Press **Save to profile**. After switching profiles, verify the selected cameras and cooling state before starting an exposure.

The guide camera belongs in Guide Camera. DSLR and mirrorless bodies use a single imaging slot. Use Preview to check that each camera downloads successfully before queuing simultaneous exposures.

## Mount

1. Assign the correct driver and connect. Use the diagnostics serial setup first if the driver cannot identify its port automatically. Read the mount's RA, Dec and tracking state and verify they are plausible.
2. Use **Tracking mode** to select a supported mode such as Sidereal for stars, Lunar or Solar. **Start tracking** and **Stop tracking** control the tracking state. **Guiding rate** is the strength of timed correction pulses as a fraction of sidereal speed. OnStep exposes 0.25×, 0.5× and 1× with the installed driver.
3. Open location and time controls to push the active site and time to the mount. Choose the IANA time zone and use the DST checkbox or a manual local time when needed. Check the mount's reported date, location and time after synchronization.
4. **Centering tolerance** is the maximum allowed pointing error after a solve, in arcseconds. A tight tolerance can require additional solves. Set solve exposure and gain in Plate Solving, or for each slot in EFW.
5. Press **Save to profile**. Use **GoTo and manual mount control** to point or jog the mount.

Set and verify mechanical clearance and the controller's travel limits before movement. Parking and Home are different controller-defined positions.

## EAF

1. Assign the attached electronic focuser and connect it. Check its absolute position, travel and temperature when those readings are supported.
2. Use position controls to move within the focuser's limits. Confirm the step direction and mechanical travel before running a large move.
3. Save the driver assignment with **Save to profile**. Use **Focus** for moving with a live preview, running autofocus and configuring automatic refocus. Use **EFW** to set filter focus offsets.

## CAA

1. Assign a rotator to the matching main camera slot. In Side by Side, use the camera labels to verify each assignment.
2. Connect and check the reported position. Enter a supported angle and use the position control after confirming cable clearance.
3. Press **Save to profile**. To match a sky angle, run **Get camera angle** in Framing and Mosaic. If AstroApp offers **Match angle with CAA**, verify the chosen rotation direction and confirm the move. Solve another frame to check the result.

The sky position angle is measured from a plate solve. It can differ from the rotator's mechanical reading because of installation angle, direction and optical geometry.

## EFW

1. Assign and connect the wheel. Select a slot and wait until the wheel confirms its position.
2. Under **Edit filter names and focus offsets**, name each installed slot and enter its focus offset in steps. Offset differences are used by configured refocusing workflows. Save the filter settings.
3. Choose the **Slew and center filter** to temporarily select a filter for plate solving. AstroApp restores the previous filter after centering. Use **Refresh filter names** to read the wheel again. Under **Centering by filter**, enter a solve exposure and gain for restrictive filters. Exposure is in seconds. A blank field falls back independently to the corresponding GoTo/Center default in Plate Solving. With no connected EFW, centering uses those defaults.
4. Press **Save to profile** to retain the slot names, offsets and centering presets. Capture groups can select a filter or keep the current one.

AstroApp uses the wheel's actual slot at the time of a centering exposure and restores the imaging gain afterward.

## Guide Camera

1. Assign a separate guide camera and connect it. Choose a guide scope in Profile management and verify its focal length in Equipment Database.
2. Under **Guiding profile**, choose a saved calibration profile for this mount and camera, or enter a name for a new one. The selected guide scope supplies the focal length. Verify focal length, guide exposure, gain and binning against the actual optics.
3. Set **RA and Dec aggressiveness** to control the fraction of measured error corrected. **Max RA/Dec correction** limits each guiding pulse in milliseconds. **Dec mode** lets corrections run in both directions, one direction, or neither. **Stability tolerance**, **duration** and **timeout** determine when guiding is settled.
4. Enable **Reuse compatible calibration automatically** to reuse matching camera, mount and geometry data. **Use guide dark library** subtracts a matching master dark where one is available. Build that library in Guiding.
5. Under **Dither**, select **Continue** or **Halt** for settle timeouts, then enable light-frame dithering and set distance in guide pixels, cadence in light frames, optional RA only, stability in arcseconds, settle time and timeout. The acquisition waits for all Side by Side cameras before one shared dither.
6. Press **Save to profile**. In the Guiding workspace, check calibration and tracking before relying on this profile in a plan.

For directional Dec guiding, AstroApp limits dithers to RA. When a dither times out, acquisition can continue if guide stars are still tracked. If all guide stars disappear, acquisition continues with mount tracking only. Guiding resumes automatically when stars return. After 60 minutes without visible stars, acquisition stops and the mount goes home.

## Powerbox

1. Assign the attached supported powerbox. If required, select and save its USB serial port before connecting.
2. Read the available voltage, current and environment telemetry. The fields depend on the driver.
3. Use the DC and USB checkboxes to control the corresponding channel or hardware group. Check the reading after each change. Some physical outlets are switched as a pair or group.
4. If the driver exposes restore-on-power-up, use that setting to control hardware persistence. Press **Save to profile** to associate the device with the rig and record its readings and settings.

Check which equipment is fed by an outlet before switching it off. Power controls can interrupt a camera download or disconnect the mount or the driver itself.

## Preview

1. Select the imaging camera from the rig. In Side by Side, choose the all-camera option to take simultaneous previews.
2. Set exposure in seconds, gain or ISO, offset and binning as supported. Increasing binning reduces image dimensions and changes the image scale. Choose a filter if the wheel is available.
3. Select **Take preview** and inspect **Latest exposure**. Crosshair adds a centering reference. Zoom magnifies the display. The ADU histogram shows the linear pixel distribution and its zoom control expands the displayed data range.
4. Select a camera tile to expand its image and histogram. Compare centering and clipping for each optical train.

Preview keeps a temporary frame. Use Quick Run, Session Planner or Calibration Frames to archive science or calibration FITS.

## Focus

1. Assign the imaging camera and EAF, open Focus and choose the intended camera in Side by Side. Take a preview or start a loop.
2. Pick a bright unsaturated star or use **Auto-select star**. Read HFD and the star preview as you move. A smaller HFD means the measured star occupies a smaller area. Compare several frames to account for seeing.
3. In **Manual focus**, **Fine step** is for small corrections and **Coarse step** is for large travel. **Travel limit** caps the requested absolute position in motor steps. Use inward/outward, or enter a position under **Go to position**. **Move and preview** produces another measurement.
4. For **Autofocus**, begin near focus. **Autofocus step size** is the distance between samples. **Initial offset** multiplies that step to choose the first position away from the starting point. **Backlash** specifies extra motor steps to take up slack on a direction reversal. Check that the focuser has enough remaining travel. Set an exposure with usable stars, start autofocus, check the focus curve and review the verification result.
5. Where automatic refocus is offered in acquisition settings, enable only the desired triggers and set their intervals, temperature thresholds, or image-quality thresholds. A filter offset is a change in focuser steps between filters.

## EAF Backlash Calculator

1. Connect a main imaging camera and absolute-position EAF, then select a saved profile. Point at a star field and bring the telescope to rough focus.
2. Open **Tools → EAF Backlash Calculator**. The exposure, step size and initial offset are shared with autofocus. Use a step size that produces a measurable HFD change on either side of focus.
3. Press **Start EAF B/S calculation**. AstroApp takes short exposures while moving the focuser through both directions, fits two HFD curves and estimates lost motion in motor steps. The routine checks the available travel before moving and rejects poor fits.
4. Review the two curves, measured backlash and recommended overshoot. Press **Apply to autofocus and save profile** to store the recommendation. Manual autofocus and scheduled automatic refocus use that compensation.
5. If the sweep fails to bracket focus, adjust the step size or initial offset and retry. Stop interrupts the measurement and attempts to restore the starting position.


## Target Visibility

The minimum altitude is checked at the selected visibility time, or the current time if the field is blank. Set Hours above minimum altitude to require a longer imaging window. The offline Sharpless Sh2 catalog is included.

1. Verify the observing site. Leave **Visibility time** blank to filter objects at the current time, or choose the intended local date and time. Enter the minimum altitude and optional **Hours above minimum altitude**. Both constraints are applied before the results are ranked. Enter coordinates manually or acquire the location.
2. Search Messier, NGC, IC, Caldwell or Sharpless (Sh2) by identifier or name, or enter target coordinates. Use **Find visible targets** to generate a list. Add favorites if you want to find the same object again.
3. Filter by target name, object type, angular size and altitude. Use the telescope and camera to apply a minimum frame fill percentage. Sorting by popularity is useful for a first pass. Set minimum Moon separation when the Moon is at least 90% illuminated if desired.
4. Read the altitude chart against the local-hour axis. The Now marker gives the current altitude. Compare time above the altitude limit with your intended integration.
5. Choose a survey source where an image is offered. Send a selected target or calculated coordinates to **Framing and Mosaic**.

Frame fill compares the target's catalog dimensions to your field of view. It is an estimate. Check the actual composition in Framing and Mosaic.

## Framing and Mosaic

Enable **Reframe** to drag the survey image and change the pointing center. Leave it unchecked to scroll normally. **Get camera angle** remains available in either state.

1. Search for a target or accept one from Target Visibility or Plate Solving. Verify RA and Dec in ICRS degrees. Select the telescope, camera and reducer or Barlow. AstroApp can select the connected imaging camera, and the camera dropdown lets you compare a different sensor.
2. Choose the offline N.I.N.A. cache or online DSS. The horizontal and vertical field sizes set the footprint. **Camera angle** is measured east of north. Drag the footprint to change the center.
3. Enable **Mosaic** for multiple panels. Set rows, columns, overlap percentage and acquisition order. Serpentine reverses alternate rows. Check the dotted panel outlines and the separate coordinate list.
4. Use **GoTo and center** for the first pointing. If the mount is parked, confirm the unpark prompt to continue, or cancel. If you move the footprint without changing the rotation, use **Recenter**. Watch the local status for the slew, test exposure, solver star count, retries and measured pointing error. Choose **Abort centering** to interrupt the operation.
5. Set the angle exposure and use **Get camera angle** for the selected camera. A solve shows the real footprint as a dotted amber overlay, the measured and planned angles, and their difference. Rotate manually or use a configured CAA and repeat the measurement.
6. Use **Send to Session planner** to transfer the target, panel centers and rotation. Save or export the framing or mosaic as JSON for later sessions. **Clear all** resets the current framing draft.

## Session Planner

1. Send a framing from Framing and Mosaic or choose **Import details from Framing Assistant**. This replaces prior planner queue entries and resets the scheduled start. If an acquisition is running, AstroApp asks before cancelling it. Existing FITS files and saved exposure groups are retained. Review the target, rotation and every panel’s coordinates.
2. Add exposure groups with the required filter, duration, count, gain or ISO, offset, binning, temperature and delay. A group sets imaging exposure parameters independently of plate-solving and focus exposures.
3. Choose **Start now** to run immediately or enter a local scheduled start time and choose **Schedule acquisition**. Confirm the displayed time and check the server clock. Keep the mini PC and rig powered while waiting.
4. Select **Start guiding**, **Turn on cooler** and **GoTo and center object** as needed. For an equatorial mount, configure the flip window, preparation pause, settling time and optional recentering. The queue displays time to flip, the waiting period, the flip itself and completion. AstroApp checks the reported pier side and skips a redundant flip if the mount is already on the post-transit side. A failed flip stops acquisition.
5. Under **After completion**, choose Home or Park if desired, and select whether to turn off cooling, disconnect equipment or shut down Ubuntu. Clearing these boxes leaves those actions out of the plan.
6. Press **Save planner settings to profile** to store these defaults without starting a plan. Save or export the observing plan for reuse. Return to the workspace to see the job and its latest committed frame.

If **GoTo and center object** is unchecked, AstroApp uses the current framing. A recent optical verification takes precedence over conflicting reported mount coordinates while the field remains the same. If the requested pointing differs, confirm the verified field explicitly or return to Framing and Mosaic to correct it. For mosaics, the exposure groups apply to each planned panel. Review the estimated time and free disk space before starting.

## GoTo

GoTo is at the top of Quick Run. The mount controls and target selection are available above the acquisition settings.

1. Connect the mount, verify its location and clock, and confirm clearance. If a requested GoTo finds the mount parked, AstroApp asks whether to unpark and continue. Search using **Find target** or enter ICRS RA and Dec in degrees. Tap the survey thumbnail to enlarge it where available.
2. **GoTo target** sends the coordinates to the mount. Use Framing and Mosaic for capture, plate solve and closed-loop centering. **GoTo Home** uses the driver-defined home position.
3. Open the floating **Mount controls** at the lower left in any workspace. Choose a **Manual slew speed** reported by the mount. Press and hold an arrow to move. Release to stop. The toolbar also offers tracking on/off, Home and Park/Unpark when supported by the connected driver.
4. Use **Stop mount motion** to request a stop. If a target is below the horizon or minimum altitude, choose a later time or a different object.

## Comet Imaging

1. Search by designation or full comet name to retrieve an ephemeris. Online lookup may be needed for recent discoveries. For an offline pointing with known coordinates, enable manual entry and supply RA in degrees or hours/minutes/seconds and Dec in degrees or DMS.
2. Verify the returned name and sky coordinates. Choose **Track on stars** to guide using a fixed star field or **Track on comet** to compensate for the object's predicted motion. Comet tracking requires a supported mount and usable motion data.
3. Set exposure duration and light-frame count. Check the assigned mount, imaging camera and guiding profile. **Start comet imaging** starts the supported pointing, centering and guiding workflow. Watch the status if a solve or guiding attempt fails.

Manual coordinates provide a position. Comet-rate compensation needs a motion estimate for the observing time.

## Quick Run

1. Use the target search and telescope controls at the top of Quick Run to point the mount. Selecting a catalog object also fills the acquisition target name. Below the GoTo controls, select the connected camera or Side by Side. Choose the intended filter per group or keep the current EFW slot.
2. Add light groups using the exposure editor. **Count** is the number of frames, **Delay** is the spacing between exposures, and optional gain, offset, bin and temperature values override the applicable settings for that group. Edit or delete groups in the table.
3. Enable guiding if desired and verify its profile and dither policy. Choose an optional scheduled time or select **Start Acquisition** now.
4. Use the queue to review progress, pause or cancel where offered. Inspect the latest exposure and its histogram. Clear eligible finished activity with **Delete all finished jobs**.

## Guiding

1. Assign the mount and camera and save guiding settings in **Profile management → Guide Camera**. Return to Guiding and verify the displayed guide camera and selected profile.
2. Start tracking and use **Loop** to check exposure, focus and star signal. Click a star in the guide preview to make it the **primary** guide star, or let AstroApp choose a bright, isolated star away from the edges. With **Multi-star guiding** (default) up to eight more stars are locked as **backups**: the guide-star consensus rejects inconsistent positions and refines the measured field displacement, and if the primary is lost (cloud, edge, satellite) the best backup is promoted without moving the lock position. The primary star is ringed in green.
3. Use **Slew and calibrate** after confirming clearance, or **Calibrate in current position**. Calibration follows PHD2: the step is calculated like PHD2's calculator from the guide focal length, guide-camera pixel size and binning, the mount's guide rate and the current declination (25 px in about 12 steps, at least 6 steps, Dec limited to 60°, rounded up to 50 ms). AstroApp moves West until the star travels 25 px, returns East, clears Dec backlash with North pulses until the star moves steadily, moves North 25 px and returns South. Rates are fitted over the measured steps. The West and East RA measurements are combined when both are reliable to separate guide-pulse response from underlying tracking drift. This improves calibration with long focal lengths, such as an OAG on an SCT. Ensure both mount axes use the same configured guide rate before calibrating. The calibration result reports measured RA/DEC rate ratio and the expected ratio at the current declination. Even with equal configured guide rates, the expected image-plane ratio is approximately the cosine of declination. A mismatch or nonorthogonal axes appears as an advisory. Severe disagreement prevents saving invalid calibration. Enable **Assume Dec orthogonal to RA** if RA periodic error disturbs the Dec measurement.
   **Meridian flip:** the calibration is flipped automatically after a flip, including when the mount flips by itself while guiding. RA always reverses. **Auto flip DEC after meridian flip** (PHD2 "Reverse Dec output after meridian flip") also reverses Dec; it is always on for OnStep and optional for other mounts. If Dec runs away right after a flip, toggle it.
   Guide algorithms use PHD2 defaults: RA Hysteresis (10 % hysteresis, 70 % aggression), Dec ResistSwitch (100 % aggression, reversal only after three deflections or one larger than 3× min-move with fast switch), 2500 ms maximum pulses and a 15 px search region.
4. Start guiding. Check RA and Dec error traces, total RMS, correction bars and star measurements. Change the graph window to inspect longer or shorter intervals. Pause or stop guiding with the corresponding control.
5. Use **Dither now** between exposures, or use the guide profile's dither settings for automated acquisition. Capture a covered guide dark library if needed and download the session CSV to review the time series.
6. Under **Guiding logs**, select a recorded session to inspect RA and DEC errors, RMS, lost-star counts and recovery events. Download a PHD2-compatible guide log for external analysis in PHD2 Log Viewer.

## Calibration Frames

Automatic flats measure every Bayer channel independently. The brightest channel is targeted to the requested ADU window, weaker channels may have different medians, and saturation triggers a shorter exposure. Aim for 15% or more of the camera’s ADU range in weaker channels. The wizard permits lower levels with adequate signal and rejects extremely weak or saturated flats. The individual channel medians, lowest channel percentage and clipping percentage are recorded in the FITS metadata. Preserve the optical configuration, gain, offset, binning and filter from the light frames. Aim for roughly 0.1 to 5 seconds with steady panel illumination where practical. Take matching dark flats at the resulting exposure duration and temperature. Flat previews use a normalized inspection stretch to reveal dust and vignetting. [ToupTek calibration guide](https://www.touptekastro.com/en-eu/blogs/tutorials/what-are-calibration-frames-in-astrophotography-and-how-to-capture).

1. Select the imaging camera or Side by Side. Use **Match a light or flat from the gallery** to copy compatible exposure, temperature and related settings into the editor. Use a light for darks, or a flat for dark flats.
2. Choose **Dark**, **Bias**, **Flat** or **Dark flat**, check count, gain, offset, binning, temperature and filter, then add the group. Cover the optical path for darks, bias and dark flats. Provide even illumination for flats.
3. For automatic flats, enter a starting exposure and enable the option. AstroApp takes test frames for each filter and camera, reduces exposure when saturation is measured, and increases it when the histogram is too low. It starts saving flats only when the measured range is acceptable. Inspect the individual channel statistics in the saved FITS metadata. A broadband filter can require a much shorter exposure than a narrowband filter on the same panel. The IMX294 rule targets 24,000 ADU with ±15% tolerance. Other supported sensors use a 50% target with a 40–60% accepted range.
4. Start acquisition and inspect the selected camera's histogram. For dark flats, select the resulting flat to match its actual exposure.
5. Use the USB transfer controls when shown to transfer calibration files, check available space and eject the drive safely.

## Image Gallery

1. Filter by target name, recorded camera model and frame type. The camera filter matches acquisition records. Select a frame to see its larger preview, ADU histogram and FITS information.
2. Download the FITS for scientific processing. Use the preview for inspection, and review saved solve and quality information where available.
3. Select one image or multiple rows to delete. Review the confirmation and verify the right selection before proceeding.
4. Open the capture file browser to select particular files and folders. Select an attached storage destination, check the capacity result, and follow transfer progress. A move removes the originals after a successful copy. Use **Safely eject USB** before unplugging the drive.

## Polar Alignment

1. Connect an equatorial mount and imaging camera, verify the site, and begin in a position with enough RA travel for two steps. Choose automatic or manual alignment.
2. For **Automatic three-point polar alignment**, set exposure settings and RA rotation and direction. The routine captures and solves three positions at fixed declination. The usual starting RA step is 10°.
3. For **Manual Polar Alignment**, take or select three solved positions while rotating the RA axis by about 10° between frames and keeping Dec fixed. Verify the site and calculate the baseline.
4. Follow the displayed **Altitude knob** and **Azimuth knob** directions. Adjust the mount mechanically and keep camera rotation and the Dec axis fixed.
5. Take a **correction exposure** or start automatic refresh at the chosen interval. Read the remaining error and the overlay showing the RA axis relative to the celestial pole. Set **Tolerance** in arcseconds and repeat until it is reached.

## Offset Calculator

1. Cap the imaging camera to obtain dark frames. Select the intended gain and binning. Keep other settings consistent with the mode you plan to use.
2. Review the sweep range and select **Start Offset calculation**. AstroApp measures the low tail of the linear dark frames at tested offsets. Use the histogram to inspect zero clipping.
3. Read the suggested lowest offset that clears the zero end. Save it to apply it to the camera and record it in Equipment Database and the active profile where those links are available.

## Plate Solving

1. Choose a saved FITS exposure or upload a local FITS, JPEG or PNG up to 128 MiB. Use a focused, long enough exposure with distinct stars. The solver uses local Astrometry.net indexes.
2. Set the **Timeout** in seconds, **Downsample factor**, and **Approximate scale** if known. Downsampling reduces the number of pixels the solver examines and can speed up large frames. The approximate scale in arcseconds per pixel limits the search to matching fields. Leave it blank if it is unknown. Ensure the installed indexes cover the camera's field of view.
3. Solve and review the coordinates, rotation, scale and catalog matches. Inspect or download the annotated image. Send a successful solve to Framing and Mosaic to plan a repeat composition.
4. Under **GoTo/Center plate-solving defaults**, enter exposure in seconds and gain. A blank gain keeps the camera's current value. EFW slot settings can override these defaults independently. Save the defaults.
5. For a timeout, check the active filter, gain, exposure, focus and index coverage. A narrow filter may need a longer exposure or higher gain than a broadband filter. Narrowband solving extracts a filtered list of star positions from the original linear frame, suppressing Bayer pedestal variations and isolated hot pixels before matching the local indexes. The progress indicator reports the source count and solver elapsed time.

## Sampling

1. Select a camera, telescope and optional reducer or extender from Equipment Database. Verify pixel size, focal length and multiplier.
2. Enter expected seeing or use measured stellar FWHM where available. Binning increases the effective pixel size. A reducer decreases the effective focal length and widens the view.
3. Read **arcseconds per pixel** and **pixels per FWHM** together. Below roughly 2 pixels per FWHM is undersampled, while higher values spread a star over more pixels. Compare the result against your guiding, focus and real seeing.

## Guidescope Suitability

1. Select the imaging camera and optics, then the guide camera and guidescope. Set the applicable binning and optical multipliers.
2. Compare the imaging scale and guide scale in arcseconds per pixel. The guide-to-imaging ratio estimates guide sampling relative to the main system. Read the suggested focal length or compare other owned equipment.
3. Check actual guiding RMS and star availability. Differential flexure and long imaging focal lengths may favor an OAG even with an acceptable sampling ratio.

## Exposure Calculator

1. Point at a representative field with the filter, gain, binning and optical setup you plan to use. Enter a short initial exposure long enough to measure the linear background.
2. Take a test light or select a relevant existing light to analyze. Use available sensor or calibration data for a better estimate. The temporary test capture is separate from the permanent science sequence.
3. Review the suggested duration, measured background, noise, clipping and limiting factor. Check another test exposure if guiding, saturation or changing sky conditions may change the result.

## Clear Outside

1. Use the active observing location, or set the location in the profile if missing.
2. Open the forecast and review the hourly display for cloud layers, precipitation probability, wind and direction, frost, temperature, dew point, fog and humidity as available. Compare the imaging window with Target Visibility.
3. Internet access is required to load the forecast. Treat forecast values as planning information and verify actual conditions at the rig.

## Equipment Database

1. Import the optional supplied inventory or add the gear you actually own. Open a category to find an entry, and use **Edit** to correct it.
2. Fill in aperture and focal length for telescopes. For cameras, enter sensor dimensions, pixel size, applicable gain or offset defaults and the driver model name when needed. These values feed framing, calculators and some capture defaults.
3. Enter the actual multiplier for reducers, extenders and Barlows. Use a separate record when the same telescope has different optical configurations. Verify model names and manufacturer specifications before saving unknown values.
4. Assign the saved optical equipment in Profile management. The inventory does not connect the hardware by itself.

## Settings

1. Set **Red night mode**, **Interface brightness** or **Fullscreen** for the device you are using.
2. In **Image storage**, choose the Ubuntu folder to hold **Astro Captures**. Check drive availability and usable space. Older captures remain associated with their original roots.
3. Under **Capture filenames**, choose optional Bin, Exposure time, Temperature, Gain and Filter. **Filter** uses the EFW slot name or the manual name when no wheel is detected. The manual field accepts up to 20 characters. The filter goes after the UTC date and before gain and is recorded in the FITS header.
4. In **Offline sky cache**, point AstroApp at the Ubuntu directory containing the N.I.N.A. cache manifest and JPEG tiles. See [the installation guide](../../INSTALLATION.md#optional-offline-nina-sky-cache) for the download steps.
5. Under account settings, an administrator can manage users and roles. Use viewer for read-only access and operator for equipment and acquisition work. Avoid sharing the administrator account.

## Diagnostics

1. Check server and disk status, solver availability and the **Requirements** checks. On installation or update, the installer allows approximately 60 seconds for the backend health check. Successful installation retains the current and previous working release, and failed staging folders are cleaned up. Compare device and driver readings with the current rig configuration.
2. To reproduce an issue, select **Enable tracing**, perform the smallest sequence that shows it, return to Diagnostics and select **Collect logs and stop**. Tracing stops when the package is collected.
3. Include the job time, camera model, driver, relevant settings and expected result when reporting an issue. Review logs for site information, paths or identifiers before sharing.

## Help

Use the contents and search to find a workspace by name, control or task. Open a section for the workflow and setting explanations, then choose **Open workspace** to try it. Use the repository's installation and hardware guides for Ubuntu setup and device compatibility.

## Video Capture

Solar-system GoTo uses the local JPL DE440s ephemeris for apparent, topocentric coordinates. An unsynced mount often lands a few degrees away, so after the GoTo AstroApp looks for the target in the camera instead of trusting the mount:

- **Found in the GoTo field:** it is centered directly.
- **Not found, wide field at night (8 arcmin or more, not the Sun):** the star field is plate-solved, the mount is synced to the solved position and the GoTo is repeated.
- **Still not found:** a square spiral of fields is searched around the ephemeris position, up to the **Search radius** (default 2°, at most 220 fields). Narrow planetary fields cover much less than the radius; the message says how far the search reached.
- **Moon and Sun:** any part of the disk counts as a sighting. When the sensor sits inside the disk, AstroApp steps outward to the limb. If the disk is much larger than the field (for example a Quark or a long focal length), it measures the limb distance at several points around the disk and computes the center by trilateration.
- After centering, the mount is **synced on the body** (INDI sync), so the next GoTo to any nearby target lands close. If the driver has no sync, AstroApp keeps the measured pointing offset for later solar-system GoTos for eight hours.

If the target is still out of reach, center it by hand with the mount arrows (or a finder) and press **Sync mount on target**, then GoTo again.

Use Video Capture for short, continuously streamed exposures of the planets, Moon, or Sun. Assign a video-capable INDI main camera and the mount in Profile management. Set the observing site and telescope or lens in the profile before using visual GoTo. Use one main camera per video session.

### Planetary

1. Open **Video Capture → Planetary**. AstroApp requests sidereal tracking on the connected mount. Confirm the reported rate in the status line.
2. Select Mercury, Venus, Mars, Jupiter, Saturn, Uranus, or Neptune. **GoTo** uses the current time and observing site to calculate its apparent position. Solar-system targets are selected in Video Capture.
3. Start at **Native (Full Sensor)** so the target is easier to find. Start video preview and adjust exposure and gain until the disk is visible with a dark background and minimal clipping. The separate **Exposure** control opens a large scrolling ruler from 1 to 2,000 milliseconds. Change it while previewing and watch the live result. Leave gain blank to use the camera's current gain.
4. Use **GoTo and center** with a connected mount and the effective focal length. The app measures image orientation and mirroring using short east and north mount moves. The tracker isolates the resolved disk from background noise. If the planet is too faint or cloud obscures it, restore a visible image before trying again.

### Lunar

1. Select **Lunar** to request the mount's lunar tracking rate. Aim at the Moon with **GoTo and center**.
2. Select **Full disk** when the entire Moon fits. Visual centering fits the illuminated outer limb with an apparent radius calculated for the observing site and time. A crescent can lack enough visible arc for a confident fit.
3. Select **Partial disk** when the outer limb is visible in a limited field. Set the effective focal length, including a Barlow or reducer. The fit can infer the disk center beyond the current view. To keep a specific region in frame, choose **Select tracking feature** and click a visible crater or terminator detail, then stop preview and select **Center selected feature**.
4. Select **Surface features** when the limb is out of view. Click a high-contrast crater or mare edge away from the border. A feature lock uses normalized cross-correlation and subpixel refinement. Choose a new feature if clouds or a large movement break the lock.

### Solar

1. Inspect and install a properly secured, undamaged front-aperture solar filter or use a certified solar telescope. Secure any unfiltered finder. Open **Solar** and acknowledge the warning only after the filter is installed. Every selection of the Solar tab presents the blocking warning again. Cancel returns to the previous mode.
2. The mount status shows whether solar tracking was accepted. A mount that lacks the solar rate reports the current rate and a warning. Solar GoTo requires the mount to accept solar tracking.
3. Use **Full disk** for the complete photosphere, **Partial disk** for a shorter limb arc, and **Solar flares and prominences** with a solar H-alpha system. Prominence mode uses the limb as its reference. Frame an individual feature with the feature selector when appropriate.
4. Avoid clipping the limb. If the fit reports insufficient visual evidence, choose a larger or more distinct arc before issuing a centering command. The software cannot verify the physical filter.

### Resolution, preview, and recording

1. **Native** reads the full sensor. The presets center a fixed crop, subject to sensor geometry and the driver's alignment limits. **Custom** accepts width and height in pixels. Draw a rectangle on a live preview to choose the location, or enter the dimensions to use a centered crop. A drawn ROI applies on the next start.
2. Fixed crops request camera subframing. **Center & Track within ROI** requests a larger sensor search window around the desired crop, then moves the output crop within the live frames. This maintains constant recorded dimensions and Bayer parity while reducing transport load. If a large search window cannot stream, AstroApp tries a smaller window and reports its actual dimensions. When the target is lost, the output crop holds its last position.
3. Enter the effective focal length in mm. **Center current field** refines the field already in view. **Centering tolerance** is in sensor pixels. Corrections are bounded, and an ambiguous frame or a mount error ends visual centering. Use **Abort slew** for an active pointing operation. **Lock tracking on the target after centering** (on by default) starts closed-loop mount guiding: AstroApp measures the planetary disk or the lunar/solar limb in the live video and sends guide pulses so the target stays at its locked position. When the disk fills the sensor and no limb is visible, the lock follows the highest-contrast surface detail near the center instead. The lock learns a steady drift (imperfect lunar or solar rate, polar alignment) and cancels it. Use **Lock on target** during any preview or recording and **Release lock** to stop. The lock keeps the mount while active and survives switching from preview to **Record SER**; it waits up to two minutes for video to resume.
4. Stop preview and choose **Record SER**. Video uses 16-bit raw capture. Set a duration or leave it blank to stop a single recording manually. For a timelapse, set **Number of videos**, **Recording duration (s)** and **Pause between videos (s)**. For example, 12 videos of 30 seconds with a 15-second pause produce 12 separate SER files. Each recording is finalized before the pause starts. The live preview and target lock remain available through the pause. The status reports completed videos and counts down to the next recording. A pause of zero starts the next recording immediately. AstroApp records the raw stream and serves a separate JPEG preview. The rate depends on camera settings, driver stream limits, USB, ROI, and storage. The display shows skipped frames when processing cannot keep up.
5. **Stop video** closes the current recording and cancels any remaining videos in the sequence, including during a pause. Download the latest SER from the workspace or retrieve it from `Video/<UTC date>/<target>/` under the configured capture root. A recording continues on the mini PC when the browser disconnects. **Cancel acquisitions** also requests video stop.
6. If no raw preview appears, check whether the driver exposes INDI video streaming and the requested pixel depth. Video reserves its camera. Use the floating **Mount controls** during preview or video. A workflow that already controls the mount, such as guiding or automated pointing, must finish before manual mount movement. Some cameras cannot stream at native resolution over their current connection. Preview tries full-resolution snapshots and then a smaller stream, reporting the actual dimensions.

### Mount sync, travel limits and centering defaults

In Profile management, choose the observing site's timezone and DST setting. Leave manual local date and time blank to use current time. Open the Mount device's Mount sync card to compare the reported location and UTC with the profile, then press Sync to mount. The mount is also synchronized when connected.

In the EAF device card, enter the maximum travel in steps and save it. A ZWO EAF uses its INDI-reported hardware limit. For drivers without a writable limit, AstroApp enforces the saved local limit for manual and automated focus movements.

Expand GoTo/Center plate-solving defaults to configure broadband and narrowband exposure, gain and retry counts independently. For a manual filter, select narrowband mode when appropriate. With an electronic filter wheel, mark narrowband filters using NB on the EFW device page and save the profile. Individual exposure and gain overrides use the matching defaults when blank. With the EFW’s **Slew and center filter** selected, the app temporarily switches to that filter and restores the previous slot after centering, including if solving fails. The acquisition queue displays the time to the meridian flip, the elapsed and remaining wait, the active flip, and its successful completion.

For a Fastar-compatible Celestron 8SE/C8, select Starizona HyperStar 8 v4 (C8) under Reducer or Barlow in Profile management. The supplied model uses 390 mm effective focal length (approximately f/1.9). Each HyperStar is specific to its telescope model. For a different HyperStar, add an equipment entry in the HyperStar category and enter the multiplier as effective focal length divided by native focal length. Save the profile to apply the optical multiplier in all focal-length calculations.
