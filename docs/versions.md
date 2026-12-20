# Versions

What a package contains, and what each piece is pinned at. Every one of these
is fixed at build time: a release is a fixed set of these versions, not
whatever was current when it was built.

| Component | Pinned at |
|---|---|
| Stock FlashForge base | `1.9.7-1.2.9-20260810`, fetched from [ghzserg/FF](https://github.com/ghzserg/FF) at build time |
| [Klipper](https://github.com/A-to-PC/klipper/tree/strata) | [`a1ea1e927`](https://github.com/A-to-PC/klipper/commit/a1ea1e927ca3c00eed0f2e76abd6e6f075865eb6) on our branch `strata`, with the `ff_*` toolchanger extras |
| [Mainsail](https://github.com/mainsail-crew/mainsail) | [`v2.19.0`](https://github.com/mainsail-crew/mainsail/releases/tag/v2.19.0) |
| [Moonraker](https://github.com/Arksine/moonraker) | [`v0.11.0`](https://github.com/Arksine/moonraker/releases/tag/v0.11.0) |
| [HelixScreen](https://github.com/A-to-PC/helixscreen) | built from our HelixScreen source (upstream `1.2.0-beta.1`), packaged as `1.2.0_beta5` |
| Board firmware (optional) | FlashForge's control 1.3.3 (FlashForge 2.0.2) board firmware, mainboard patched by `tools/mainboard-patch` (reports `?-20260529_142047-strata`) |

How the pieces fit together on the printer — which of them is a service, what
starts what, and what stays stock — is [How it works](how-it-works.md).
