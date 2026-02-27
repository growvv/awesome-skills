# awesome-skills

Standalone OpenClaw/Codex skills extracted for XiaoHongShu automation.

## Repository Layout

```text
awesome-skills/
  skills/
    xiaohongshu-comment/
    xiaohongshu-ops/
    xhs_comment/
```

## Skills

### 1) `xiaohongshu-comment`

- One random comment per run via `mcporter + xiaohongshu-mcp`
- Includes dry-run, exclusion filters, rate limit, and local history
- Dependency check:

```bash
./skills/xiaohongshu-comment/scripts/check_dependencies.sh
```

### 2) `xhs_comment`

- Universal VibeSurf-based XiaoHongShu operations:
- `comment-user-first`
- `browse-comment`
- `post` (draft/publish)
- Includes OpenClaw helper wrappers (`xhs_openclaw_cron.sh`, `xhs_openclaw_celebrate.sh`)
- Dependency check:

```bash
./skills/xhs_comment/scripts/check_dependencies.sh
```

### 3) `xiaohongshu-ops`

- General XiaoHongShu operations via `mcporter + xiaohongshu-mcp`
- Includes feed browse/search, random comments, comment replies, DM auto-reply, image/video publish, and campaign helper
- Dependency check:

```bash
./skills/xiaohongshu-ops/scripts/check_dependencies.sh
```

## Install Into OpenClaw

Copy a skill folder into your OpenClaw skills directory:

```bash
cp -R ./skills/xiaohongshu-comment ~/.openclaw/skills/
cp -R ./skills/xhs_comment ~/.openclaw/skills/
cp -R ./skills/xiaohongshu-ops ~/.openclaw/skills/
```

Then verify:

```bash
openclaw skills info xiaohongshu-comment
openclaw skills info xhs_comment
openclaw skills info xiaohongshu-ops
```

## Notes

- `xhs_comment/scripts/xhs_openclaw_celebrate.sh` is self-contained now and uses:
- default image: `skills/xhs_comment/assets/openclaw_skill_default.png`
- override image via env: `XHS_IMAGE_PATH=/abs/path/your.png`
