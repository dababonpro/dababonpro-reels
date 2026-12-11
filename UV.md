# uv + ruff

Rust-powered Python tooling for the reels pipeline. The heavy work stays in ffmpeg / APIs; this only speeds install and lint.

## Install (once)

```powershell
winget install astral-sh.uv
# or: powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex"
uv tool install ruff
```

## Use in this repo

From the repo root:

```powershell
uv pip install -r requirements.txt
uvx ruff check scripts
uvx ruff format --check scripts
```

`pyproject.toml` configures Ruff. Do not auto-format the whole tree without review.
