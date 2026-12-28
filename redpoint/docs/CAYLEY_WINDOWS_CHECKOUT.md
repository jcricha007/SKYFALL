# Cayley byte-preserving Windows checkout

Windows acceptance of the initial Cayley draft stack found that a checkout using
`core.autocrlf=true` rewrote the pinned source and `SNAPSHOT.json` as CRLF. The lab
then correctly refused to launch with **Cayley source snapshot manifest identity
mismatch**. The expected manifest SHA-256 is
`76c4d567913904c2341da6e4e3f2689867497b8b062ab88a6585b9978b09d329`.

The REDPOINT-scoped `.gitattributes` now marks the entire Cayley snapshot `-text`.
All 51 upstream files and the REDPOINT manifest retain their exact Git bytes on
fresh Windows checkouts, including binary images, JavaScript and dotfiles. This
does not change a vendor file, weaken the hash verifier, change global Git
settings, or alter the separately managed OXCART snapshot.

An existing checkout may still contain files rewritten before these attributes
arrived. Prefer a fresh isolated worktree at the new draft head. Do not edit the
manifest or change its expected hash to accept the converted bytes. Preserve and
inspect local changes before restoring any existing files.

The regression test builds and checks out a temporary Git index with
`core.autocrlf=true`, then verifies every source byte. A second test retains the
hard failure on a rewritten manifest. Windows application, WebGL, SITL and
Unreal runtime acceptance are separate from this checkout test.
