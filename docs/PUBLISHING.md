# Publishing to GitHub

## First push

Create an empty repository on GitHub. Do not ask GitHub to add a README,
`.gitignore`, or license because this project already contains them.

From PowerShell in the project root:

```powershell
git add .
git status
git commit -m "Initial public release"
git remote add origin https://github.com/YOUR_USERNAME/hm-btn-mod-tool.git
git push -u origin main
```

Before committing, confirm that `git status` does not list ROMs, translation
workspaces, `project/`, `build/`, or `dist/`.

After the push, open the repository's **Actions** page and wait for the CI
workflow to pass.

## Publish a Windows release

Only create a version tag after CI is green and the version in
`src/hm_btn_tool/_version.py` is correct:

```powershell
git tag -a v1.0.0 -m "HM BTN Mod Tool 1.0.0"
git push origin v1.0.0
```

The tag starts the Windows release workflow. It runs the public tests, builds
the portable GUI and CLI, verifies that the archive contains no game or
workspace data, and uploads the ZIP plus its SHA-256 checksum to GitHub
Releases.

## Normal updates

```powershell
git status
git add .
git commit -m "Describe the change"
git push
```

Never commit ROMs, extracted game data, personal translation workspaces,
generated patches, or portable build output.
