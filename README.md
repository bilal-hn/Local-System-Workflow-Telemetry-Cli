# CORZ — Chronically Online Replicated Zygote

**CORZ** is a locally-hosted personal behavioral simulation and AI companion agent designed to observe, learn, predict, and replicate personal digital workflows, habits, and communication patterns.

## Architecture Highlights
- **Privacy-First**: Operates strictly locally; raw keystrokes and passwords are never logged.
- **Environment-Conditioned**: Built natively for multi-OS environments (CachyOS + Hyprland, Windows, Linux Mint).
- **3-Tier Data Model**: Raw observations -> Semantic events -> Derived behaviors.
- **Hardware Efficient**: Designed for reference hardware (Intel i5 quad-core, 16GB RAM, integrated GPU).

## Phase 1 Quickstart
```bash
# Start background observation
corz run

# Check active status & stats
corz status
corz stats

# Pause & Resume recording
corz pause
corz resume

# Goal tracking
corz goal "build phase 1 collector"
corz goal done
```
