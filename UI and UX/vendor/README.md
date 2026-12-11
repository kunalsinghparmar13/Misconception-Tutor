# Vendored browser libraries

The pages load no scripts from other hosts, except the in-browser Python preview, which loads Pyodide
v0.26.4 from `cdn.jsdelivr.net/pyodide/v0.26.4/full/` (about 10 MB of WebAssembly; the CSP allows only that path). These files are copied byte for byte from the published npm
packages (npm checks each package against the registry's signed sha512 on download) and are loaded with
`integrity` hashes. `tests/test_vendor_scripts.py` fails if a file and its hash in the HTML ever differ.

| File | Package | sha384 |
|---|---|---|
| `supabase-js-2.118.0.umd.js` | `@supabase/supabase-js@2.118.0`, `dist/umd/supabase.js` | `TcHRA3zBbn+Lexh5n+Oil4guNPOS3rjNDpGRAN46u/s/mB2IZ50ceC6TYDU2yvgK` |
| `three-0.170.0.module.min.js` | `three@0.170.0`, `build/three.module.min.js` (loaded by `ex/three-kit.js` with `import()`, which takes no integrity attribute) | `IDC7sAMAIMB/TZ6dgKKPPAKZ2bXXXP8+FBMBC8cU319eBhKITx+PaalhfDkDNH28` |
| `gsap-3.12.5.min.js` | `gsap@3.12.5`, `dist/gsap.min.js` (GSAP standard licence, in the file header) | `g4NTh/Iv5PPU4xPyhEWqPcwtNXOvdaDI8LLnyYfyNZOjKJeYQyjzQ9X5275eBjpt` |
| `ScrollTrigger-3.12.5.min.js` | `gsap@3.12.5`, `dist/ScrollTrigger.min.js` | `Z3REaz79l2IaAZqJsSABtTbhjgOUYyV3p90XNnAPCSHg3EMTz1fouunq9WZRtj3d` |
| `model-viewer-4.0.0.min.js` | `@google/model-viewer@4.0.0`, `dist/model-viewer.min.js` | `sr9b4Ux0WhAUGclJ0ym0FSY2zSOMmNSn0bP/SA0e6bNCrpn/5W3QL8mm+LdlQMKw` |

To upgrade one: `npm pack <package>@<version>`, copy the file here under a new versioned name, add it to
`VENDOR_FILES` in `backend/api.py`, compute `openssl dgst -sha384 -binary FILE | openssl base64 -A`, and
update the `<script>` tags and this table.
