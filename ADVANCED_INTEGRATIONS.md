> Historical planning notes. See [README](README.md) and the [current checklist](IMPLEMENTATION_CHECKLIST.md) for the web implementation.

# Advanced integrations

Plate solving, dithering, autofocus, remote archival and persistent mini-PC sequence execution are not implemented. Basic PHD2 controls are experimental, as described below. None is a standard Alpaca endpoint. Any future implementation must explicitly document its separate service protocol, installation and safety behavior; Android-only sequences cannot be assumed to survive application termination or network loss.

The experimental PHD2 workspace connects to the optional PHD2 event server (default TCP 4400) on a trusted LAN. Select and configure the guide camera and mount in PHD2 itself, verify the names in the app, then connect equipment, loop exposures, find a star and request guiding. PHD2 performs calibration and sends corrections. The app does not select PHD2's equipment profile or guarantee its camera identity against Alpaca IDs; the user must verify it. Guiding is asynchronous and a successful request does not establish that calibration or guiding succeeded. The app does not yet implement guide graphs, settling monitoring, dithering or robust reconnection. PHD2 operation and equipment conflicts have not been tested end to end.
