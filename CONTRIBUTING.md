# Contributing

## Development setup

```powershell
python -m pip install -e ".[dev]"
ruff format --check .
ruff check .
mypy src/hm_btn_tool/application src/hm_btn_tool/domain src/hm_btn_tool/game_profile.py src/hm_btn_tool/project.py
python -m pytest -m "not rom"
```

Never commit ROMs, extracted game files, translation workspaces, generated
patches, or build artifacts.

Binary format changes require:

- a synthetic round-trip test;
- a malformed/capacity failure test;
- an opt-in real-ROM integration assertion when applicable;
- confirmation that a build failure leaves no final partial output.

New graphics codecs implement `GraphicCodec`, register explicitly, and remain
read-only until encode/decode round-trip behavior is proven.

Use feature-focused commits. Keep Qt and argparse out of domain/application
modules.
