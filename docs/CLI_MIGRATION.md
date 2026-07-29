# CLI migration from 0.5.x

Version 1.0 uses project-centric grouped commands. There are no aliases for
the old commands.

| 0.5.x | 1.0 |
|---|---|
| `inspect ROM` | `rom inspect ROM` |
| `init-project PROJECT ROM` | `project init ROM WORKSPACE` |
| `extract-text ROM CSV` | `text extract PROJECT` |
| `validate ROM CSV` | `text validate PROJECT` |
| `preview-font ROM CSV FONT OUTPUT` | `font preview PROJECT --output OUTPUT` |
| `inspect-images ROM MANIFEST` | `graphics scan PROJECT` |
| `export-images ...` | `graphics export PROJECT OUTPUT ...` |
| `export-composites ...` | `graphics composite PROJECT OUTPUT ...` |
| `import-image ...` | `graphics import PROJECT ASSET PNG` |
| `validate-images ...` | `graphics validate PROJECT` |
| `build ROM CSV FONT OUTPUT` | `project build PROJECT --output OUTPUT` |
| `apply-patch SOURCE PATCH OUTPUT` | `patch apply SOURCE PATCH OUTPUT` |

Font placement and build defaults now come from files referenced by the
project document rather than repeated CLI flags.
