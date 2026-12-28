# Suite workbench identity

This increment applies the approved selected logo from SKYFALL PR486 and its
application palette to the real application, without replacing any workflow
with a host demonstration panel. Assets are application-owned package data;
SKYFALL is not a runtime dependency. The original rendered lockup is unchanged
and its SHA-256 and source commit are recorded beside it. Missing or corrupt
artwork leaves a text identity and functional navigation.

The common workbench direction is document/project context and commands above,
model/workflow navigation at left, the actual editor/viewport/results centrally,
selection-driven properties, and persistent job/save/quality status. This PR
starts with identity and consistent dark controls. It does **not** claim a full
common-shell redesign or full native embedding. Existing workflows, result
color scales, units, numerical gates and engine capabilities are unchanged.

Palette tokens are accessible interpretations of the selected artwork, not
measured user-specified hex values. Warning/error/result colors keep their
semantic meaning. Tk styles for WHISPER and PROMETHEUS are prefixed and applied
to owned subtrees; REDPOINT retains its existing standalone theme API. Native
workspaces should run in isolated interpreters to avoid legacy global themes
affecting their host. Third-party/native auxiliary viewers retain their own UI.

Tests cover exact asset provenance, text contrast, image fallback and toolkit
state/host-style isolation where a display is available. Live Windows visual
acceptance is required before marking this presentation increment ready.
