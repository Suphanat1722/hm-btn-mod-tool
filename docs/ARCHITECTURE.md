# Architecture

HM BTN Mod Tool separates game rules, application workflows, and user
interfaces so new first-party mod systems can be added without coupling them
to Qt or argparse.

## Dependency direction

```text
CLI / Qt GUI
     │
application use cases
     │
domain + feature contracts
     │
disc/filesystem/image/VCDIFF adapters
```

- `domain` contains immutable build operations and invariants.
- `game_profile` identifies a supported game revision and exposes its layout.
- `features` contains stable internal facades for text, font, graphics, and
  patching. Graphics codecs are registered through `GraphicCodec`.
- `application.ModApplication` is the project-centric boundary used by CLI
  and progressively by the GUI.
- Legacy top-level modules remain compatibility adapters while large codecs
  and binary algorithms are migrated behind feature contracts.
- Qt workers live in `ui.tasks`; models and filters live in `ui.models`.
  Background tasks communicate through progress and cancellation contracts.

## Build invariants

Builds validate every input before publishing an output. Feature plans produce
ordered `LogicalPatch` values. `PatchSet` rejects conflicting overlapping
writes. The build then:

1. copies the source ROM to staging;
2. applies logical writes and repairs Mode 2 Form 1 EDC/ECC;
3. verifies changed sectors and rebuilt content;
4. creates and round-trips the VCDIFF patch;
5. publishes auxiliary artifacts and the BIN last.

Adding a feature must not write directly to a final output. It must expose
validation, produce conflict-checkable patch operations, and provide a
post-build verifier.

## Supported profile

Version 1.0 ships one profile: `hm-btn-usa`. Profile selection is explicit in
project schema v2. External package plugins are intentionally out of scope;
new profiles and codecs are registered in the source tree and covered by
synthetic tests.
