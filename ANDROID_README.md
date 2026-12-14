# Alpaca Observatory (early development)

Native Android project for direct local-network ASCOM Alpaca access. This is an incomplete development preview, **not an observatory controller ready for operation**. It currently offers IPv4 broadcast discovery, manual HTTP/HTTPS server entry, management API device enumeration, basic device readings, and a limited set of experimental controls. It does not provide continuous safety monitoring or safety automation. Experimental controls have not been validated against a simulator or physical equipment. Do not depend on it for an imaging session or physical safety.

Open in Android Studio with SDK 34 and JDK 17, or run `./gradlew assembleDebug testDebugUnitTest`. The intended debug APK path is `app/build/outputs/apk/debug/app-debug.apk`; existence and validation are reported in `IMPLEMENTATION_CHECKLIST.md`. Release signing requires your own credentials and Android Studio's signed bundle/APK wizard; no signing keys are provided.

The app contains original code and uses official ASCOM OpenAPI definitions in `spec/` under their included MIT license. See [coverage](ALPACA_API_COVERAGE.md), [architecture](ARCHITECTURE.md), [testing](TESTING.md), and [network setup](NETWORK_SETUP.md).
