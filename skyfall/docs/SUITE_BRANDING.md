# SKYFALL flight application identity

SKYFALL is the name of the standalone simulator in this repository. Launch it
with `scripts/Start-Skyfall.ps1`. The Python distribution is `skyfall-flight`.
The console command and import name are both `skyfall`. The Windows launcher
uses isolated mode to ignore packages on a shell's `PYTHONPATH`.

The original 192 × 190 outline stag and wordmark are stored in
[`skyfall.png`](../src/skyfall/resources/branding/skyfall.png). The desktop
windows, VALINOR review and Cayley lab use this same local file. The staging
script copies it into the host's view directory. The image hash is pinned in
`tests/test_branding.py`. No service or other checkout supplies artwork at runtime.

The flight and engineering windows display the SKYFALL name even when artwork
is unavailable. Images belong to the window that loaded them. Other tools in
a hosted session retain their own icons and colors.

Keep the earlier suite launcher separate. Its project archive reader, the
aircraft exchange format and external producer identifiers are compatibility
interfaces. See [migration and compatibility](SKYFALL_MIGRATION.md) before
changing filenames, transport headers, or document identifiers.
