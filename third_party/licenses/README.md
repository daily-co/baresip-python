# Licenses of the libraries in the wheels

The wheels contain these libraries in binary form. Each folder holds the license files of one
library, copied unchanged from the package or source release the wheel is built from. The wheel
carries them, with the licenses of baresip, libre and libg722, in
`baresip_python-<version>.dist-info/licenses/`.

| Folder | Library | Linux wheels | macOS wheels |
|---|---|---|---|
| `openssl-1.1.1k-el8` | OpenSSL 1.1.1 (AlmaLinux 8 `openssl-libs`) | yes | no |
| `openssl-3` | OpenSSL 3 (Homebrew `openssl@3`) | no | yes |
| `opus` | libopus | yes, inside the extension | yes |
| `libvpx` | libvpx | yes, inside the extension | yes |
| `opencore-amr` | opencore-amr (AMR-NB, and AMR-WB decoding) | yes, inside the extension | yes |
| `vo-amrwbenc` | vo-amrwbenc (AMR-WB encoding) | yes, inside the extension | yes, inside the extension |
| `alsa-lib` | ALSA's libasound (AlmaLinux 8 `alsa-lib`) | yes | no |

The wheels' vo-amrwbenc is changed from its release by the patches in
`third_party/patches/vo-amrwbenc`.

`scripts/wheel_smoke.py` checks every built wheel: a bundled library without a folder here
fails the build.
