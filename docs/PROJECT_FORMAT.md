# Project format

Project schema version 2 is a portable JSON document:

```json
{
  "schema_version": 2,
  "game_profile": "hm-btn-usa",
  "rom": {
    "path": "game.bin",
    "sha256": "41f81532a5fd70d6f79e7b5750513c35eee732d5e31ba144a1db7e90d84d97de"
  },
  "resources": {
    "translations": "translation.csv",
    "font_profile": "font-profile.json",
    "graphics_manifest": "graphics/manifest.json",
    "graphics_overrides": "graphics/overrides.json"
  },
  "text": {
    "wrap_columns": 30
  },
  "build": {
    "output_directory": "build",
    "create_patch": true,
    "accept_font_warnings": false
  }
}
```

Relative paths resolve from the project file. UI state is not part of the
portable document; it is stored in Windows application settings.

Flat 0.5.x project JSON is recognized as schema v1. It is migrated in memory
when opened. The first explicit save creates a timestamped v1 backup under
`.hm-btn/backups` before writing schema v2.

Translation CSV, font-profile JSON, graphics-manifest schema 2, and
graphics-overrides schema 1 retain their existing formats.
