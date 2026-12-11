# Local System & Workflow Telemetry CLI

A locally-hosted Linux system telemetry daemon and CLI (`corz`) that observes, structures, and stores desktop, shell, browser, git, and communication workflows in SQLite. Built with a privacy-first design on Linux (CachyOS + Hyprland), it captures multi-modal system activity into a 3-tier behavioral data model designed to train and condition a local personal AI assistant.

---

## Core Design Principles

- **Strictly Local & Privacy-First:** All telemetry stays on-device in `~/.local/share/corz/`. Raw keystrokes and passwords are never logged; only allowlisted shortcuts and filtered window metadata are recorded.
- **Environment-Conditioned:** Automatically fingerprints the active OS, desktop environment, window manager, editor, and browser so behaviors are tied to the exact environment they occurred in.
- **Adaptive Sampling:** Dynamically switches between a base polling interval (20s) and a burst interval (2.5s) during active workflows, backing off when idle (300s threshold).
- **Hardware-Efficient:** Lightweight Python daemon (`psutil`, `sqlite3`, `PyYAML`, `Pillow`) built to run continuously in the background on standard laptop hardware.

---

## Architecture & 3-Tier Data Model

All observers report to `CollectorEngine` (`corz/collector/engine.py`), which coordinates sampling, privacy filtering, and persistence via `MemoryManager` (`corz/memory/memory_manager.py`) into a relational SQLite database (`corz/memory/schema.sql`).

### Tier 1: Raw Observations
Captures timestamped, low-level system and user events conditioned on `environment_id`.

### Tier 2: Semantic Events & Episodes
Aggregates raw observations into meaningful activities (`semantic_events`) and groups them into goal-directed sequences (`episodes` and `episode_events`).

### Tier 3: Derived Behaviors & Behavioral Profiles
Extracts recurring patterns (`derived_behavior`) and situation-to-action probability mappings (`behavioral_profile`) for downstream local model training and inference.

---

## How Each Data Source Is Logged

### 1. Environment Context (`environment`)
- **Observer:** `EnvironmentDetector` (`corz/collector/environment_detector.py`)
- **What is logged:** `environment_id` (unique fingerprint), `os`, `desktop_environment`, `window_manager` (e.g., Hyprland), `keybind_config_version`, `browser`, `editor`, `other_software`, and `first_seen_at`.
- **Purpose:** Ensures telemetry and future AI predictions remain aware of OS-specific tooling and keybindings.

### 2. Application & Window Focus (`raw_events`)
- **Observer:** `AppObserver` (`corz/collector/app_observer.py`)
- **What is logged:** Active `application`, `window_title`, `workspace`, `input_summary`, `screenshot_path`, `timestamp`, and `collection_rule_id`.
- **Filtering:** Before any event or screenshot is saved, `ExclusionFilter` checks the app name and window title against configured blocklists.

### 3. Screen Context (`raw_events.screenshot_path`)
- **Observer:** `ScreenshotObserver` (`corz/collector/screenshot_observer.py`)
- **What is logged:** Periodic compressed screenshots (default: every 20s, max width 1920px, quality 30) stored locally and referenced by path in `raw_events`.
- **Safeguards:** Automatically skipped whenever an excluded application or sensitive window title is active.

### 4. Keyboard Shortcuts (`input_shortcuts`)
- **Observer:** `InputObserver` (`corz/collector/input_observer.py`)
- **What is logged:** Only shortcuts matching the explicit `keybind_shortcut_allowlist` (e.g., `SUPER+*`, `CTRL+C`, `CTRL+V`, `CTRL+X`, `CTRL+Z`, `CTRL+S`, `CTRL+SHIFT+*`, `ALT+TAB`, `ALT+F4`), along with `inferred_action` and `confidence`.
- **Safeguards:** Arbitrary typing and sensitive text input are never captured.

### 5. Terminal & Shell Commands (`terminal_history`)
- **Observer:** `ShellObserver` (`corz/collector/shell_observer.py`) and `corz record-cmd`
- **What is logged:** Executed `command`, working directory (`cwd`), `exit_code`, `duration_seconds`, and `timestamp`.
- **Integration:** Supports automatic Fish shell hook installation via `corz install-fish-hook`.

### 6. Browser Activity (`browser_activity`)
- **Observer:** `BrowserObserver` (`corz/collector/browser_observer.py`)
- **What is logged:** `domain`, `action_type` (`search`, `watch`, `prompt`, `repo`, `browse`), `query_or_title`, `url`, and `timestamp`.

### 7. Git & Repository Activity (`git_activity`)
- **Observer:** `GitObserver` (`corz/collector/git_observer.py`)
- **What is logged:** `repo_name`, `repo_path`, `branch`, `commit_hash`, `commit_message`, `files_changed`, `lines_added`, and `lines_deleted`.

### 8. Session Goals & Episodes (`episodes`, `episode_events`, `semantic_events`)
- **Manager:** `GoalManager` (`corz/collector/goal_manager.py`)
- **What is logged:** Explicit user-declared session goals (`corz goal "<description>"`), start/end timestamps, `outcome`, and ordered `sequence_no` links to `semantic_events`.

### 9. Conversations & Contacts (`conversation_episodes`, `people`)
- **Integration:** `ChatBridgeServer` (`corz/integrations/chat_bridge.py`, local HTTP bridge on `127.0.0.1:8989`) and CLI importer (`corz chat import`).
- **What is logged:** `participants`, `context`, `topic`, `transcript`, `observed_patterns`, and `consent_status` (default: `anonymized`), alongside a local `people` knowledge base tracking relationships and topics.

### 10. Tool Calls & Permission Auditing (`tool_calls`, `permission_log`)
- **What is logged:** Tool invocations (`tool_name`, `arguments`, `result`, `permission_decision`) and matched policy rules (`rule_matched`, `decision`) to enforce path-restricted read/write/execution boundaries.

---

## Privacy, Exclusions & Retention Safeguards

- **Application & Title Exclusions:** Configured in `corz/config/config.yaml`. Password managers (`1Password`, `KeePassXC`, `Bitwarden`) and sensitive window titles (`*password*`, `*private*`, `*incognito*`, `*banking*`, `*vault*`) are blocked from logging and screenshot capture.
- **Retention Safety Lock:** `RetentionGuard` (`corz/memory/retention_guard.py`) enforces `safety_lock: true` and `enable_auto_deletion: false` by default, preventing silent or accidental deletion of historical data.
- **Hygiene Verification:** Run `corz verify` to audit database integrity, training utility, and privacy compliance.

---

## How the Logged Data Trains a Local AI

The SQLite database is structured specifically to serve as an offline dataset for training and evaluating a personalized local AI model without sending data to external servers:

1. **Sequence & Workflow Modeling (Tier 1 -> Tier 2):**
   - `raw_events`, `terminal_history`, `browser_activity`, and `git_activity` are aligned by timestamp and `environment_id` into `semantic_events`.
   - Goal-tagged `episodes` provide natural training trajectories: given a goal and current context (active app, working directory, recent commands), a model learns to predict the next likely workflow step or CLI command.

2. **Situation-to-Action Behavioral Policy (Tier 2 -> Tier 3):**
   - `derived_behavior` labels recurring habits with confidence scores, while `behavioral_profile` maps `situation_features` to `action_probabilities`.
   - This enables lightweight local models or classifiers to anticipate routine actions (e.g., workspace switching, project setup, or debugging sequences) with minimal compute.

3. **Personalized Communication & Context Conditioning:**
   - `conversation_episodes` and `people` provide consented, anonymized conversational patterns, topics, and tone examples for fine-tuning or retrieval-augmented generation (RAG) in a local LLM.

4. **Safe Autonomous Execution:**
   - `tool_calls` and `permission_log` create an auditable dataset of allowed vs. denied actions under `config.yaml` policies (`allow_path_restricted`, `ask`, `deny`), ensuring any future agent operates within strict local filesystem and command boundaries.

---

## Project Structure

```text
corz/
├── corz/
│   ├── cli.py                  # CLI entry point and subcommands
│   ├── config/
│   │   └── config.yaml         # Sampling, exclusions, retention, and permission policies
│   ├── collector/
│   │   ├── engine.py           # Central daemon orchestrating all observers
│   │   ├── adaptive_sampler.py # Base/burst/idle polling controller
│   │   ├── app_observer.py     # Active window and workspace observer
│   │   ├── screenshot_observer.py
│   │   ├── input_observer.py   # Allowlist-only shortcut logger
│   │   ├── shell_observer.py   # Terminal command & exit-code tracking
│   │   ├── browser_observer.py # Browser search/visit extraction
│   │   ├── git_observer.py     # Local repository & commit tracking
│   │   ├── goal_manager.py     # Session episode & goal tracking
│   │   ├── environment_detector.py
│   │   ├── exclusion_filter.py # App & window-title privacy filter
│   │   └── verify.py           # Privacy hygiene & dataset verification
│   ├── memory/
│   │   ├── schema.sql          # 15-table SQLite schema
│   │   ├── memory_manager.py   # Database connection & CRUD layer
│   │   └── retention_guard.py  # Failsafe retention policy enforcement
│   └── integrations/
│       └── chat_bridge.py      # Local HTTP chat bridge & history importer
└── pyproject.toml
```

---

## Installation & Quickstart

### Install
```bash
git clone https://github.com/bilal-hn/<repo-name>.git
cd <repo-name>
python -m venv .venv
source .venv/bin/activate
pip install -e .
```

### Daemon & Lifecycle Commands
```bash
# Start the telemetry collector engine
corz run

# Start with a custom configuration file
corz run --config /path/to/config.yaml

# Check collector status and database statistics
corz status
corz stats

# Pause, resume, or toggle recording (useful for window-manager keybindings)
corz pause
corz resume
corz toggle
```

### Goal Tracking
```bash
# Start a goal-tagged episode
corz goal "debug systemd service startup"

# Complete or clear the active goal
corz goal done
corz goal clear
```

### Systemd & Shell Integration (Linux)
```bash
# Install Fish shell hook to log terminal commands, exit codes, and durations
corz install-fish-hook

# Install systemd user service for automatic background startup
corz setup-service

# Verify privacy hygiene and dataset readiness
corz verify
```

### Chat Bridge & Contacts
```bash
# Check chat bridge status or list recorded episodes
corz chat status
corz chat list -n 20

# Import historical DiscordChatExporter JSON logs
corz chat import path/to/export.json --username your_handle

# Manage tracked contacts and topics
corz people list
corz people tag "username" --rel "peer"
```
