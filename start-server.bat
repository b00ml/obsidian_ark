@echo off
cd /d E:\vibe_coding\ark-v2\main
python -m uv run --all-packages python -m ark_core serve --config "E:\零时\ark.toml"
