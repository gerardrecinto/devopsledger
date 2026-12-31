# FIPS 140

DevOpsLedger is not FIPS validated and ships no validated module.

- The app writes no cryptography. It uses HMAC-SHA256 and SHA-256 from Python, and RSA/ECDSA verification from PyJWT and `cryptography`.
- The `python:3.13-slim` image's OpenSSL is not a validated module. `cryptography` wheels bundle their own OpenSSL.
- AES-256 at rest is done by your database and disks. Using AES-256 does not make it FIPS validated.

To meet 3.13.11 you need a module on the [CMVP list](https://csrc.nist.gov/projects/cryptographic-module-validation-program/validated-modules/search), running in its approved mode, on an operating environment its certificate covers. That means rebuilding the images on such a base and building `cryptography` against its OpenSSL. Not done or tested here.

FIPS 140-2 certificates moved to the historical list in September 2026 ([NIST transition page](https://csrc.nist.gov/projects/fips-140-3-transition-effort)). Plan on 140-3.
