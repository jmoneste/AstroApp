# Alpaca API coverage matrix

Generated from the official ASCOM OpenAPI definitions in `spec/`, downloaded 2026-11-17. Response and capability details are specified in the linked local YAML definitions. All operations are unimplemented unless marked below. The generic transport does not itself constitute device support.

| Method and path | Parameters | Success response | Capability / notes | Status |
|---|---|---|---|---|
| GET `/setup` | — | see specification | Primary browser web page for the overall collection of devices | Not implemented |
| GET `/setup/v1/{device_type}/{device_number}/setup` | device_type, device_number | see specification | Configuration web page for the specified device | Not implemented |
| GET `/management/apiversions` | ClientIDQuery, ClientTransactionIDQuery | see specification | Supported Alpaca API versions | Partial: management read |
| GET `/management/v1/description` | ClientIDQuery, ClientTransactionIDQuery | see specification | Summary information about this device as a whole | Partial: management read |
| GET `/management/v1/configureddevices` | ClientIDQuery, ClientTransactionIDQuery | see specification | Summary information about each available ASCOM device | Partial: management read |
| PUT `/{device_type}/{device_number}/action` | device_type, device_number, form body: see specification | StringResponse | Invokes the named device-specific action. | Not implemented |
| PUT `/{device_type}/{device_number}/commandblind` | device_type, device_number, form body: see specification | MethodResponse | Transmits an arbitrary string to the device | Not implemented |
| PUT `/{device_type}/{device_number}/commandbool` | device_type, device_number, form body: see specification | BoolResponse | Transmits an arbitrary string to the device and returns a boolean value from the device. | Not implemented |
| PUT `/{device_type}/{device_number}/commandstring` | device_type, device_number, form body: see specification | StringResponse | Transmits an arbitrary string to the device and returns a string value from the device. | Not implemented |
| PUT `/{device_type}/{device_number}/connect` | device_type, device_number, form body: see specification | MethodResponse | Starts an asynchronous connect to the device. | Not implemented |
| GET `/{device_type}/{device_number}/connected` | device_type, device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Retrieves the connected state of the device | Not implemented |
| PUT `/{device_type}/{device_number}/connected` | device_type, device_number, form body: see specification | MethodResponse | Sets the connected state of the device | Not implemented |
| GET `/{device_type}/{device_number}/connecting` | device_type, device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Completion variable for the asynchronous Connect() and Disconnect() methods. | Not implemented |
| GET `/{device_type}/{device_number}/description` | device_type, device_number, ClientIDQuery, ClientTransactionIDQuery | StringResponse | Device description | Not implemented |
| GET `/{device_type}/{device_number}/devicestate` | device_type, device_number, ClientIDQuery, ClientTransactionIDQuery | DeviceStateResponse | Returns the device's operational state in a single call. | Not implemented |
| PUT `/{device_type}/{device_number}/disconnect` | device_type, device_number, form body: see specification | MethodResponse | Starts an asynchronous disconnect from the device. | Not implemented |
| GET `/{device_type}/{device_number}/driverinfo` | device_type, device_number, ClientIDQuery, ClientTransactionIDQuery | StringResponse | Device driver description | Not implemented |
| GET `/{device_type}/{device_number}/driverversion` | device_type, device_number, ClientIDQuery, ClientTransactionIDQuery | StringResponse | Driver Version | Not implemented |
| GET `/{device_type}/{device_number}/interfaceversion` | device_type, device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | The ASCOM Device interface version number that this device supports. | Not implemented |
| GET `/{device_type}/{device_number}/name` | device_type, device_number, ClientIDQuery, ClientTransactionIDQuery | StringResponse | Device name | Not implemented |
| GET `/{device_type}/{device_number}/supportedactions` | device_type, device_number, ClientIDQuery, ClientTransactionIDQuery | StringArrayResponse | Returns the list of action names supported by this driver. | Not implemented |
| GET `/camera/{device_number}/bayeroffsetx` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the X offset of the Bayer matrix. | Not implemented |
| GET `/camera/{device_number}/bayeroffsety` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the Y offset of the Bayer matrix. | Not implemented |
| GET `/camera/{device_number}/binx` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntMinimum1Response | Returns the binning factor for the X axis. | Not implemented |
| PUT `/camera/{device_number}/binx` | device_number, form body: see specification | MethodResponse | Sets the binning factor for the X axis. | Not implemented |
| GET `/camera/{device_number}/biny` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntMinimum1Response | Returns the binning factor for the Y axis. | Not implemented |
| PUT `/camera/{device_number}/biny` | device_number, form body: see specification | MethodResponse | Sets the binning factor for the Y axis. | Not implemented |
| GET `/camera/{device_number}/camerastate` | device_number, ClientIDQuery, ClientTransactionIDQuery | CameraStateResponse | Returns the camera operational state. | Not implemented |
| GET `/camera/{device_number}/cameraxsize` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the width of the CCD camera chip. | Not implemented |
| GET `/camera/{device_number}/cameraysize` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the height of the CCD camera chip. | Not implemented |
| GET `/camera/{device_number}/canabortexposure` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the camera can abort exposures. | Not implemented |
| GET `/camera/{device_number}/canasymmetricbin` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the camera supports asymmetric binning. | Not implemented |
| GET `/camera/{device_number}/canfastreadout` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the camera has a fast readout mode. | Not implemented |
| GET `/camera/{device_number}/cangetcoolerpower` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the camera's cooler power setting can be read. | Not implemented |
| GET `/camera/{device_number}/canpulseguide` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether this camera supports pulse guiding. | Not implemented |
| GET `/camera/{device_number}/cansetccdtemperature` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether this camera supports setting the CCD temperature. | Not implemented |
| GET `/camera/{device_number}/canstopexposure` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether this camera can stop an exposure that is in progress. | Not implemented |
| GET `/camera/{device_number}/ccdtemperature` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the current CCD temperature in degrees Celsius | Not implemented |
| GET `/camera/{device_number}/cooleron` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Returns the current cooler on/off state. | Not implemented |
| PUT `/camera/{device_number}/cooleron` | device_number, form body: see specification | MethodResponse | Turns the camera cooler on and off | Not implemented |
| GET `/camera/{device_number}/coolerpower` | device_number, ClientIDQuery, ClientTransactionIDQuery | PercentDoubleResponse | Returns the present cooler power level | Not implemented |
| GET `/camera/{device_number}/electronsperadu` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the gain of the camera in photoelectrons per A/D unit. | Not implemented |
| GET `/camera/{device_number}/exposuremax` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the maximum exposure time supported by StartExposure. | Not implemented |
| GET `/camera/{device_number}/exposuremin` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the Minimium exposure time supported by StartExposure. | Not implemented |
| GET `/camera/{device_number}/exposureresolution` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the smallest increment in exposure time supported by StartExposure. | Not implemented |
| GET `/camera/{device_number}/fastreadout` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Returns whenther Fast Readout Mode is enabled. | Not implemented |
| PUT `/camera/{device_number}/fastreadout` | device_number, form body: see specification | MethodResponse | Sets whether Fast Readout Mode is enabled. | Not implemented |
| GET `/camera/{device_number}/fullwellcapacity` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Reports the full well capacity of the camera in electrons, at the current camera settings. | Not implemented |
| GET `/camera/{device_number}/gain` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the camera's gain (GAIN VALUE MODE) OR the index of the selected camera gain description in the Gains array (GAINS INDEX MODE). | Not implemented |
| PUT `/camera/{device_number}/gain` | device_number, form body: see specification | MethodResponse | Sets the camera's gain (GAIN VALUE MODE) OR the index of the selected camera gain description in the Gains array (GAINS INDEX MODE). | Not implemented |
| GET `/camera/{device_number}/gainmax` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Maximum Gain value of that this camera supports | Not implemented |
| GET `/camera/{device_number}/gainmin` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Minimum Gain value of that this camera supports | Not implemented |
| GET `/camera/{device_number}/gains` | device_number, ClientIDQuery, ClientTransactionIDQuery | StringArrayResponse | List of Gain names supported by the camera | Not implemented |
| GET `/camera/{device_number}/hasshutter` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the camera has a mechanical shutter | Not implemented |
| GET `/camera/{device_number}/heatsinktemperature` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the current heat sink temperature in degrees Celsius. | Not implemented |
| GET `/camera/{device_number}/imagearray` | device_number, ClientIDQuery, ClientTransactionIDQuery | ImageArrayResponse | Returns an array of integers containing the exposure pixel values | Not implemented |
| GET `/camera/{device_number}/imagearrayvariant` | device_number, ClientIDQuery, ClientTransactionIDQuery | ImageArrayVariantResponse | Returns an array of numbers containing the exposure pixel values | Not implemented |
| GET `/camera/{device_number}/imageready` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates that an image is ready to be downloaded | Not implemented |
| GET `/camera/{device_number}/ispulseguiding` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates that the camera is pulse guideing. | Not implemented |
| GET `/camera/{device_number}/lastexposureduration` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Duration of the last exposure (seconds) | Not implemented |
| GET `/camera/{device_number}/lastexposurestarttime` | device_number, ClientIDQuery, ClientTransactionIDQuery | LastExposureStartTimeResponse | Start time of the last exposure in FITS standard format CCYY-MM-DDThh:mm:ss[.sss...]. The time must be UTC. | Not implemented |
| GET `/camera/{device_number}/maxadu` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Camera's maximum ADU value | Not implemented |
| GET `/camera/{device_number}/maxbinx` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntMinimum1Response | Maximum binning for the camera X axis | Not implemented |
| GET `/camera/{device_number}/maxbiny` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntMinimum1Response | Maximum binning for the camera Y axis | Not implemented |
| GET `/camera/{device_number}/numx` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the current subframe width in binned pixels. | Not implemented |
| PUT `/camera/{device_number}/numx` | device_number, form body: see specification | MethodResponse | Sets the current subframe width in binned pixels. | Not implemented |
| GET `/camera/{device_number}/numy` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the current subframe height in binned pixels. | Not implemented |
| PUT `/camera/{device_number}/numy` | device_number, form body: see specification | MethodResponse | Sets the current subframe height in binned pixels. | Not implemented |
| GET `/camera/{device_number}/offset` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the camera's offset (OFFSET VALUE MODE) OR the index of the selected camera offset description in the offsets array (OFFSETS INDEX MODE). | Not implemented |
| PUT `/camera/{device_number}/offset` | device_number, form body: see specification | MethodResponse | Sets the camera's offset (OFFSET VALUE MODE) OR the index of the selected camera offset description in the offsets array (OFFSETS INDEX MODE). | Not implemented |
| GET `/camera/{device_number}/offsetmax` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Maximum offset value of that this camera supports | Not implemented |
| GET `/camera/{device_number}/offsetmin` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Minimum offset value of that this camera supports | Not implemented |
| GET `/camera/{device_number}/offsets` | device_number, ClientIDQuery, ClientTransactionIDQuery | StringArrayResponse | List of offset names supported by the camera | Not implemented |
| GET `/camera/{device_number}/percentcompleted` | device_number, ClientIDQuery, ClientTransactionIDQuery | PercentIntResponse | Indicates percentage completeness of the current operation | Not implemented |
| GET `/camera/{device_number}/pixelsizex` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Width of CCD chip pixels (microns) | Not implemented |
| GET `/camera/{device_number}/pixelsizey` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Height of CCD chip pixels (microns) | Not implemented |
| GET `/camera/{device_number}/readoutmode` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Indicates the canera's readout mode as an index into the array ReadoutModes | Not implemented |
| PUT `/camera/{device_number}/readoutmode` | device_number, form body: see specification | MethodResponse | Set the camera's readout mode | Not implemented |
| GET `/camera/{device_number}/readoutmodes` | device_number, ClientIDQuery, ClientTransactionIDQuery | StringArrayResponse | Returns a string list of available readout modes | Not implemented |
| GET `/camera/{device_number}/sensorname` | device_number, ClientIDQuery, ClientTransactionIDQuery | StringResponse | Returns the camera's sensor name | Not implemented |
| GET `/camera/{device_number}/sensortype` | device_number, ClientIDQuery, ClientTransactionIDQuery | SensorTypeResponse | Returns a value indicating whether the sensor is monochrome, or what Bayer matrix it encodes. | Not implemented |
| GET `/camera/{device_number}/setccdtemperature` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the current camera cooler setpoint in degrees Celsius. | Not implemented |
| PUT `/camera/{device_number}/setccdtemperature` | device_number, form body: see specification | MethodResponse | Set the camera's cooler setpoint (degrees Celsius). | Not implemented |
| GET `/camera/{device_number}/startx` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the current subframe X axis start position in binned pixels | Not implemented |
| PUT `/camera/{device_number}/startx` | device_number, form body: see specification | MethodResponse | Sets the current subframe X axis start position in binned pixels | Not implemented |
| GET `/camera/{device_number}/starty` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the current subframe Y axis start position in binned pixels | Not implemented |
| PUT `/camera/{device_number}/starty` | device_number, form body: see specification | MethodResponse | Sets the current subframe Y axis start position in bined pixels | Not implemented |
| GET `/camera/{device_number}/subexposureduration` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Camera's sub-exposure interval | Not implemented |
| PUT `/camera/{device_number}/subexposureduration` | device_number, form body: see specification | MethodResponse | Sets the current Sub Exposure Duration | Not implemented |
| PUT `/camera/{device_number}/abortexposure` | device_number, form body: see specification | MethodResponse | Aborts the current exposure and returns the camera to Idle state. | Not implemented |
| PUT `/camera/{device_number}/pulseguide` | device_number, form body: see specification | MethodResponse | Pulse guide in the specified direction for the specified time. | Not implemented |
| PUT `/camera/{device_number}/startexposure` | device_number, form body: see specification | MethodResponse | Starts an exposure | Not implemented |
| PUT `/camera/{device_number}/stopexposure` | device_number, form body: see specification | MethodResponse | Stops the current exposure | Not implemented |
| GET `/covercalibrator/{device_number}/brightness` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the current calibrator brightness | Not implemented |
| GET `/covercalibrator/{device_number}/calibratorchanging` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Completion variable for calibrator brightness changes. | Not implemented |
| GET `/covercalibrator/{device_number}/calibratorstate` | device_number, ClientIDQuery, ClientTransactionIDQuery | CalibratorStatusResponse | Returns the state of the calibration device | Not implemented |
| GET `/covercalibrator/{device_number}/covermoving` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Completion variable for cover open and close operations. | Not implemented |
| GET `/covercalibrator/{device_number}/coverstate` | device_number, ClientIDQuery, ClientTransactionIDQuery | CoverStatusResponse | Returns the state of the device cover" | Not implemented |
| GET `/covercalibrator/{device_number}/maxbrightness` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the calibrator's maximum Brightness value. | Not implemented |
| PUT `/covercalibrator/{device_number}/calibratoroff` | device_number, form body: see specification | MethodResponse | Turns the calibrator off | Not implemented |
| PUT `/covercalibrator/{device_number}/calibratoron` | device_number, form body: see specification | MethodResponse | Turns the calibrator on at the specified brightness | Not implemented |
| PUT `/covercalibrator/{device_number}/closecover` | device_number, form body: see specification | MethodResponse | Initiates cover closing | Not implemented |
| PUT `/covercalibrator/{device_number}/haltcover` | device_number, form body: see specification | MethodResponse | Stops any cover movement that may be in progress | Not implemented |
| PUT `/covercalibrator/{device_number}/opencover` | device_number, form body: see specification | MethodResponse | Initiates cover opening. | Not implemented |
| GET `/dome/{device_number}/altitude` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | The dome altitude (degrees - horizon zero, increasing positive to 90 zenith). | Not implemented |
| GET `/dome/{device_number}/athome` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome is in the home position. | Not implemented |
| GET `/dome/{device_number}/atpark` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome is at the park position | Not implemented |
| GET `/dome/{device_number}/azimuth` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | The dome azimuth (degrees - North zero, increasing clockwise: 90 East, 180 South, 270 West) | Not implemented |
| GET `/dome/{device_number}/canfindhome` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome can find the home position. | Not implemented |
| GET `/dome/{device_number}/canpark` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome can be parked. | Not implemented |
| GET `/dome/{device_number}/cansetaltitude` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome altitude can be set | Not implemented |
| GET `/dome/{device_number}/cansetazimuth` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome azimuth can be set | Not implemented |
| GET `/dome/{device_number}/cansetpark` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome park position can be set | Not implemented |
| GET `/dome/{device_number}/cansetshutter` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome shutter can be opened | Not implemented |
| GET `/dome/{device_number}/canslave` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome supports slaving to a telescope | Not implemented |
| GET `/dome/{device_number}/cansyncazimuth` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome azimuth position can be synched | Not implemented |
| GET `/dome/{device_number}/shutterstatus` | device_number, ClientIDQuery, ClientTransactionIDQuery | ShutterStateResponse | Status of the dome shutter or roll-off roof | Not implemented |
| GET `/dome/{device_number}/slaved` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the dome is slaved to the telescope | Not implemented |
| PUT `/dome/{device_number}/slaved` | device_number, form body: see specification | MethodResponse | Sets whether the dome is slaved to the telescope | Not implemented |
| GET `/dome/{device_number}/slewing` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the any part of the dome is moving | Not implemented |
| PUT `/dome/{device_number}/abortslew` | device_number, form body: see specification | MethodResponse | Immediately cancel current dome operation. | Not implemented |
| PUT `/dome/{device_number}/closeshutter` | device_number, form body: see specification | MethodResponse | Close the shutter or otherwise shield telescope from the sky. | Not implemented |
| PUT `/dome/{device_number}/findhome` | device_number, form body: see specification | MethodResponse | Start operation to search for the dome home position. | Not implemented |
| PUT `/dome/{device_number}/openshutter` | device_number, form body: see specification | MethodResponse | Open shutter or otherwise expose telescope to the sky. | Not implemented |
| PUT `/dome/{device_number}/park` | device_number, form body: see specification | MethodResponse | Rotate dome in azimuth to park position. | Not implemented |
| PUT `/dome/{device_number}/setpark` | device_number, form body: see specification | MethodResponse | Set the current azimuth, altitude position of dome to be the park position | Not implemented |
| PUT `/dome/{device_number}/slewtoaltitude` | device_number, form body: see specification | MethodResponse | Slew the dome to the given altitude position. | Not implemented |
| PUT `/dome/{device_number}/slewtoazimuth` | device_number, form body: see specification | MethodResponse | Slew the dome to the given azimuth position. | Not implemented |
| PUT `/dome/{device_number}/synctoazimuth` | device_number, form body: see specification | MethodResponse | Synchronize the current position of the dome to the given azimuth. | Not implemented |
| GET `/filterwheel/{device_number}/focusoffsets` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntArrayResponse | Returns an integer array of filter focus offsets | Not implemented |
| GET `/filterwheel/{device_number}/names` | device_number, ClientIDQuery, ClientTransactionIDQuery | StringArrayResponse | Filter wheel filter names | Not implemented |
| GET `/filterwheel/{device_number}/position` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the current filter wheel position | Not implemented |
| PUT `/filterwheel/{device_number}/position` | device_number, form body: see specification | MethodResponse | Sets the filter wheel position | Not implemented |
| GET `/focuser/{device_number}/absolute` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the focuser is capable of absolute position. | Not implemented |
| GET `/focuser/{device_number}/ismoving` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the focuser is currently moving. | Not implemented |
| GET `/focuser/{device_number}/maxincrement` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the focuser's maximum increment size. | Not implemented |
| GET `/focuser/{device_number}/maxstep` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the focuser's maximum step size. | Not implemented |
| GET `/focuser/{device_number}/position` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the focuser's current position. | Not implemented |
| GET `/focuser/{device_number}/stepsize` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the focuser's step size. | Not implemented |
| GET `/focuser/{device_number}/tempcomp` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Retrieves the state of temperature compensation mode | Not implemented |
| PUT `/focuser/{device_number}/tempcomp` | device_number, form body: see specification | MethodResponse | Sets the device's temperature compensation mode. | Not implemented |
| GET `/focuser/{device_number}/tempcompavailable` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the focuser has temperature compensation. | Not implemented |
| GET `/focuser/{device_number}/temperature` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the focuser's current temperature. | Not implemented |
| PUT `/focuser/{device_number}/halt` | device_number, form body: see specification | MethodResponse | Immediatley stops focuser motion. | Not implemented |
| PUT `/focuser/{device_number}/move` | device_number, form body: see specification | MethodResponse | Moves the focuser to a new position. | Not implemented |
| GET `/observingconditions/{device_number}/averageperiod` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the time period over which observations will be averaged | Not implemented |
| PUT `/observingconditions/{device_number}/averageperiod` | device_number, form body: see specification | MethodResponse | Sets the time period over which observations will be averaged | Not implemented |
| GET `/observingconditions/{device_number}/cloudcover` | device_number, ClientIDQuery, ClientTransactionIDQuery | PercentDoubleResponse | Returns the amount of sky obscured by cloud | Not implemented |
| GET `/observingconditions/{device_number}/dewpoint` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the atmospheric dew point at the observatory | Not implemented |
| GET `/observingconditions/{device_number}/humidity` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the atmospheric humidity at the observatory | Not implemented |
| GET `/observingconditions/{device_number}/pressure` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the atmospheric pressure at the observatory. | Not implemented |
| GET `/observingconditions/{device_number}/rainrate` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the rain rate at the observatory. | Not implemented |
| GET `/observingconditions/{device_number}/skybrightness` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the sky brightness at the observatory | Not implemented |
| GET `/observingconditions/{device_number}/skyquality` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the sky quality at the observatory | Not implemented |
| GET `/observingconditions/{device_number}/skytemperature` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the sky temperature at the observatory | Not implemented |
| GET `/observingconditions/{device_number}/starfwhm` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the seeing at the observatory | Not implemented |
| GET `/observingconditions/{device_number}/temperature` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the temperature at the observatory (°C) | Not implemented |
| GET `/observingconditions/{device_number}/winddirection` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the wind direction at the observatory | Not implemented |
| GET `/observingconditions/{device_number}/windgust` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the peak 3 second wind gust at the observatory over the last 2 minutes | Not implemented |
| GET `/observingconditions/{device_number}/windspeed` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the wind speed at the observatory. | Not implemented |
| PUT `/observingconditions/{device_number}/refresh` | device_number, form body: see specification | MethodResponse | Refreshes sensor values from hardware. | Not implemented |
| GET `/observingconditions/{device_number}/sensordescription` | device_number, SensorName (required), ClientIDQuery, ClientTransactionIDQuery | StringResponse | Return a sensor description | Not implemented |
| GET `/observingconditions/{device_number}/timesincelastupdate` | device_number, SensorName (required), ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Return the time since the sensor value was last updated | Not implemented |
| GET `/rotator/{device_number}/canreverse` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | True if the Rotator supports the Reverse method. | Not implemented |
| GET `/rotator/{device_number}/ismoving` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Returns True if the rotator is currently moving to a new position. | Not implemented |
| GET `/rotator/{device_number}/mechanicalposition` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the rotator's mechanical current position (degrees). | Not implemented |
| GET `/rotator/{device_number}/position` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the rotator's current position (degrees). | Not implemented |
| GET `/rotator/{device_number}/reverse` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Returns the rotator’s Reverse state. | Not implemented |
| PUT `/rotator/{device_number}/reverse` | device_number, form body: see specification | MethodResponse | Sets the rotator’s Reverse state. | Not implemented |
| GET `/rotator/{device_number}/stepsize` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the minimum StepSize (degrees). | Not implemented |
| GET `/rotator/{device_number}/targetposition` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the destination position angle (degrees). | Not implemented |
| PUT `/rotator/{device_number}/halt` | device_number, form body: see specification | MethodResponse | Immediatley stops rotator motion. | Not implemented |
| PUT `/rotator/{device_number}/move` | device_number, form body: see specification | MethodResponse | Moves the rotator to a new position relative to the current position. | Not implemented |
| PUT `/rotator/{device_number}/moveabsolute` | device_number, form body: see specification | MethodResponse | Moves the rotator to a new absolute position (degrees). | Not implemented |
| PUT `/rotator/{device_number}/movemechanical` | device_number, form body: see specification | MethodResponse | Moves the rotator to a new raw mechanical position (degrees). | Not implemented |
| PUT `/rotator/{device_number}/sync` | device_number, form body: see specification | MethodResponse | Syncs the rotator to the specified position angle without moving it. | Not implemented |
| GET `/safetymonitor/{device_number}/issafe` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the monitored state is safe for use. | Not implemented |
| GET `/switch/{device_number}/maxswitch` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | The number of switch devices managed by this driver | Not implemented |
| GET `/switch/{device_number}/canasync` | device_number, SwitchNumberQuery, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Returns a Flag indicating whether the specified switch can operate asynchronously. | Not implemented |
| GET `/switch/{device_number}/canwrite` | device_number, SwitchNumberQuery, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the specified switch device can be written to | Not implemented |
| GET `/switch/{device_number}/getswitch` | device_number, SwitchNumberQuery, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Return the state of the specified switch device as a boolean | Not implemented |
| GET `/switch/{device_number}/getswitchdescription` | device_number, SwitchNumberQuery, ClientIDQuery, ClientTransactionIDQuery | StringResponse | Returns the description of the specified switch device | Not implemented |
| GET `/switch/{device_number}/getswitchname` | device_number, SwitchNumberQuery, ClientIDQuery, ClientTransactionIDQuery | StringResponse | Returns the name of the specified switch device | Not implemented |
| GET `/switch/{device_number}/getswitchvalue` | device_number, SwitchNumberQuery, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the value of the specified switch device as a double | Not implemented |
| GET `/switch/{device_number}/minswitchvalue` | device_number, SwitchNumberQuery, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the minimum value of the specified switch device as a double | Not implemented |
| GET `/switch/{device_number}/maxswitchvalue` | device_number, SwitchNumberQuery, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Gets the maximum value of the specified switch device as a double | Not implemented |
| PUT `/switch/{device_number}/setasync` | device_number, form body: see specification | MethodResponse | Sets a switch's boolean state asynchronously | Not implemented |
| PUT `/switch/{device_number}/setasyncvalue` | device_number, form body: see specification | MethodResponse | Set a switch's double value asynchronously | Not implemented |
| PUT `/switch/{device_number}/setswitch` | device_number, form body: see specification | MethodResponse | Sets a switch device to the specified boolean state | Not implemented |
| PUT `/switch/{device_number}/setswitchname` | device_number, form body: see specification | MethodResponse | Sets a switch device name to the specified value | Not implemented |
| PUT `/switch/{device_number}/setswitchvalue` | device_number, form body: see specification | MethodResponse | Sets a switch device to the specified double value | Not implemented |
| GET `/switch/{device_number}/statechangecomplete` | device_number, SwitchNumberQuery, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Completion variable for asynchronous switch state change operations. | Not implemented |
| GET `/switch/{device_number}/switchstep` | device_number, SwitchNumberQuery, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the step size that this device supports. | Not implemented |
| GET `/telescope/{device_number}/alignmentmode` | device_number, ClientIDQuery, ClientTransactionIDQuery | AlignmentModeResponse | Returns the current mount alignment mode | Not implemented |
| GET `/telescope/{device_number}/altitude` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the mount's altitude above the horizon (degrees). | Not implemented |
| GET `/telescope/{device_number}/aperturearea` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the telescope's aperture (square meters). | Not implemented |
| GET `/telescope/{device_number}/aperturediameter` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the telescope's effective aperture (meters). | Not implemented |
| GET `/telescope/{device_number}/athome` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the mount is at the home position. | Not implemented |
| GET `/telescope/{device_number}/atpark` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope is at the park position. | Not implemented |
| GET `/telescope/{device_number}/azimuth` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the mount's azimuth (degrees, North-referenced, positive East/clockwise). | Not implemented |
| GET `/telescope/{device_number}/canfindhome` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the mount can find the home position. | Not implemented |
| GET `/telescope/{device_number}/canpark` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope can be parked. | Not implemented |
| GET `/telescope/{device_number}/canpulseguide` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope can be pulse guided. | Not implemented |
| GET `/telescope/{device_number}/cansetdeclinationrate` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the DeclinationRate property can be changed. | Not implemented |
| GET `/telescope/{device_number}/cansetguiderates` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the GuideRate property can be changed. | Not implemented |
| GET `/telescope/{device_number}/cansetpark` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope park position can be set. | Not implemented |
| GET `/telescope/{device_number}/cansetpierside` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope SideOfPier can be set. | Not implemented |
| GET `/telescope/{device_number}/cansetrightascensionrate` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the RightAscensionRate can be changed. | Not implemented |
| GET `/telescope/{device_number}/cansettracking` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the Tracking state can be changed. | Not implemented |
| GET `/telescope/{device_number}/canslew` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope can slew synchronously. | Not implemented |
| GET `/telescope/{device_number}/canslewaltaz` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope can slew synchronously to AltAz coordinates. | Not implemented |
| GET `/telescope/{device_number}/canslewaltazasync` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope can slew asynchronously to AltAz coordinates. | Not implemented |
| GET `/telescope/{device_number}/canslewasync` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope can slew asynchronously to equatorial coordinates. | Not implemented |
| GET `/telescope/{device_number}/cansync` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope can sync to equatorial coordinates. | Not implemented |
| GET `/telescope/{device_number}/cansyncaltaz` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope can sync to Alt/Az coordinates. | Not implemented |
| GET `/telescope/{device_number}/canunpark` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope can be unparked. | Not implemented |
| GET `/telescope/{device_number}/declination` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the mount's declination (degrees). | Not implemented |
| GET `/telescope/{device_number}/declinationrate` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the telescope's declination tracking rate (arcseconds per SI second). | Not implemented |
| PUT `/telescope/{device_number}/declinationrate` | device_number, form body: see specification | MethodResponse | Sets the telescope's declination tracking rate (arcseconds per SI second). | Not implemented |
| GET `/telescope/{device_number}/doesrefraction` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether atmospheric refraction correction is applied to coordinates. | Not implemented |
| PUT `/telescope/{device_number}/doesrefraction` | device_number, form body: see specification | MethodResponse | Determines whether atmospheric refraction correction is applied to coordinates. | Not implemented |
| GET `/telescope/{device_number}/equatorialsystem` | device_number, ClientIDQuery, ClientTransactionIDQuery | EquatorialCoordinateTypeResponse | Returns the current equatorial coordinate system used by this telescope. | Not implemented |
| GET `/telescope/{device_number}/focallength` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the telescope's focal length (meters). | Not implemented |
| GET `/telescope/{device_number}/guideratedeclination` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the  current Declination rate offset for telescope guiding (degrees/sec). | Not implemented |
| PUT `/telescope/{device_number}/guideratedeclination` | device_number, form body: see specification | MethodResponse | Sets the  current Declination rate offset for telescope guiding (degrees/sec). | Not implemented |
| GET `/telescope/{device_number}/guideraterightascension` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the  current RightAscension rate offset for telescope guiding (degrees/sec). | Not implemented |
| PUT `/telescope/{device_number}/guideraterightascension` | device_number, form body: see specification | MethodResponse | Sets the  current RightAscension rate offset for telescope guiding (degrees/sec). | Not implemented |
| GET `/telescope/{device_number}/ispulseguiding` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope is currently executing a PulseGuide command | Not implemented |
| GET `/telescope/{device_number}/rightascension` | device_number, ClientIDQuery, ClientTransactionIDQuery | RightAscensionResponse | Returns the mount's right ascension coordinate (hours). | Not implemented |
| GET `/telescope/{device_number}/rightascensionrate` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the telescope's right ascension tracking rate (arcseconds per sidereal second). | Not implemented |
| PUT `/telescope/{device_number}/rightascensionrate` | device_number, form body: see specification | MethodResponse | Sets the telescope's right ascension tracking rate (arcseconds per sidereal second). | Not implemented |
| GET `/telescope/{device_number}/sideofpier` | device_number, ClientIDQuery, ClientTransactionIDQuery | PierSideResponse | Returns the mount's pointing state. | Not implemented |
| PUT `/telescope/{device_number}/sideofpier` | device_number, form body: see specification | MethodResponse | Sets the mount's pointing state. | Not implemented |
| GET `/telescope/{device_number}/siderealtime` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the local apparent sidereal time. | Not implemented |
| GET `/telescope/{device_number}/siteelevation` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the observing site's elevation above mean sea level (metres). | Not implemented |
| PUT `/telescope/{device_number}/siteelevation` | device_number, form body: see specification | MethodResponse | Sets the observing site's elevation above mean sea level (metres). | Not implemented |
| GET `/telescope/{device_number}/sitelatitude` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the observing site's latitude (degrees). | Not implemented |
| PUT `/telescope/{device_number}/sitelatitude` | device_number, form body: see specification | MethodResponse | Sets the observing site's latitude. | Not implemented |
| GET `/telescope/{device_number}/sitelongitude` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the observing site's longitude (degrees, positive East, WGS84). | Not implemented |
| PUT `/telescope/{device_number}/sitelongitude` | device_number, form body: see specification | MethodResponse | Sets the observing site's longitude. | Not implemented |
| GET `/telescope/{device_number}/slewing` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope is currently slewing. | Not implemented |
| GET `/telescope/{device_number}/slewsettletime` | device_number, ClientIDQuery, ClientTransactionIDQuery | IntResponse | Returns the post-slew settling time. | Not implemented |
| PUT `/telescope/{device_number}/slewsettletime` | device_number, form body: see specification | MethodResponse | Sets the post-slew settling time (seconds). | Not implemented |
| GET `/telescope/{device_number}/targetdeclination` | device_number, ClientIDQuery, ClientTransactionIDQuery | DeclinationResponse | Returns the current target declination (degrees, positive North). | Not implemented |
| PUT `/telescope/{device_number}/targetdeclination` | device_number, form body: see specification | MethodResponse | Sets the target declination of a slew or sync (degrees, positive North) | Not implemented |
| GET `/telescope/{device_number}/targetrightascension` | device_number, ClientIDQuery, ClientTransactionIDQuery | DoubleResponse | Returns the current target right ascension (hours). | Not implemented |
| PUT `/telescope/{device_number}/targetrightascension` | device_number, form body: see specification | MethodResponse | Sets the target right ascension of a slew or sync (hours). | Not implemented |
| GET `/telescope/{device_number}/tracking` | device_number, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope is tracking. | Not implemented |
| PUT `/telescope/{device_number}/tracking` | device_number, form body: see specification | MethodResponse | Enables or disables telescope tracking. | Not implemented |
| GET `/telescope/{device_number}/trackingrate` | device_number, ClientIDQuery, ClientTransactionIDQuery | DriveRateResponse | Returns the current tracking rate. | Not implemented |
| PUT `/telescope/{device_number}/trackingrate` | device_number, form body: see specification | MethodResponse | Sets the mount's tracking rate. | Not implemented |
| GET `/telescope/{device_number}/trackingrates` | device_number, ClientIDQuery, ClientTransactionIDQuery | DriveRatesResponse | Returns a collection of supported DriveRates values. | Not implemented |
| GET `/telescope/{device_number}/utcdate` | device_number, ClientIDQuery, ClientTransactionIDQuery | TelescopeUTCDateResponse | Returns the UTC date/time of the telescope's internal clock as a string. | Not implemented |
| PUT `/telescope/{device_number}/utcdate` | device_number, form body: see specification | MethodResponse | Sets the UTC date/time of the telescope's internal clock. | Not implemented |
| PUT `/telescope/{device_number}/abortslew` | device_number, form body: see specification | MethodResponse | Immediatley stops a slew in progress. | Not implemented |
| GET `/telescope/{device_number}/axisrates` | device_number, ClientIDQuery, ClientTransactionIDQuery, AxisQuery | AxisRatesResponse | Returns the rates at which the telescope may be moved about the specified axis (degrees / second). | Not implemented |
| GET `/telescope/{device_number}/canmoveaxis` | device_number, AxisQuery, ClientIDQuery, ClientTransactionIDQuery | BoolResponse | Indicates whether the telescope can move the requested axis. | Not implemented |
| GET `/telescope/{device_number}/destinationsideofpier` | device_number, RightAscensionQuery, DeclinationQuery, ClientIDQuery, ClientTransactionIDQuery | PierSideResponse | Predicts the pointing state after a German equatorial mount slews to given coordinates. | Not implemented |
| PUT `/telescope/{device_number}/findhome` | device_number, form body: see specification | MethodResponse | Moves the mount to its "home" position. | Not implemented |
| PUT `/telescope/{device_number}/moveaxis` | device_number, form body: see specification | MethodResponse | Moves a telescope axis at the given rate (degrees / second). | Not implemented |
| PUT `/telescope/{device_number}/park` | device_number, form body: see specification | MethodResponse | Parks the mount | Not implemented |
| PUT `/telescope/{device_number}/pulseguide` | device_number, form body: see specification | MethodResponse | Moves the scope in the given direction for the given time. | Not implemented |
| PUT `/telescope/{device_number}/setpark` | device_number, form body: see specification | MethodResponse | Sets the current position as the telescope's park position. | Not implemented |
| PUT `/telescope/{device_number}/slewtoaltaz` | device_number, form body: see specification | MethodResponse | Synchronously slew to the given Alt/Az coordinates. | Not implemented |
| PUT `/telescope/{device_number}/slewtoaltazasync` | device_number, form body: see specification | MethodResponse | Asynchronously slew to the given Alt/Az coordinates. | Not implemented |
| PUT `/telescope/{device_number}/slewtocoordinates` | device_number, form body: see specification | MethodResponse | Synchronously slew to the given equatorial coordinates. | Not implemented |
| PUT `/telescope/{device_number}/slewtocoordinatesasync` | device_number, form body: see specification | MethodResponse | Asynchronously slew to the given equatorial coordinates. | Not implemented |
| PUT `/telescope/{device_number}/slewtotarget` | device_number, form body: see specification | MethodResponse | Synchronously slew to the TargetRightAscension and TargetDeclination coordinates. | Not implemented |
| PUT `/telescope/{device_number}/slewtotargetasync` | device_number, form body: see specification | MethodResponse | Asynchronously slew to the TargetRightAscension and TargetDeclination coordinates. | Not implemented |
| PUT `/telescope/{device_number}/synctoaltaz` | device_number, form body: see specification | MethodResponse | Sync to the given Alt/Az coordinates. | Not implemented |
| PUT `/telescope/{device_number}/synctocoordinates` | device_number, form body: see specification | MethodResponse | Syncs to the given equatorial coordinates. | Not implemented |
| PUT `/telescope/{device_number}/synctotarget` | device_number, form body: see specification | MethodResponse | Syncs to the TargetRightAscension and TargetDeclination coordinates. | Not implemented |
| PUT `/telescope/{device_number}/unpark` | device_number, form body: see specification | MethodResponse | Unparks the mount. | Not implemented |
