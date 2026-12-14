# Network setup

Place Android and the Alpaca server on a trusted isolated observatory LAN; allow UDP 32227 for discovery and the configured TCP server port. Client isolation, routed subnets and host firewalls may prevent broadcast discovery; use the server's explicit HTTP(S) URL and port in that case. Discovery currently uses IPv4 limited broadcast only. It uses the server address in the response packet and the `AlpacaPort` in the payload.

An HTTP Alpaca server normally provides neither encryption nor authentication: anyone with network access may be able to control equipment. Do not forward Alpaca ports to the public Internet. HTTPS uses Android's normal certificate validation; custom trust, pinning, credentials and restrictive per-server cleartext policies are not implemented. The current preview permits cleartext traffic at the application level, and therefore does not yet meet the requested trusted-server security model.
