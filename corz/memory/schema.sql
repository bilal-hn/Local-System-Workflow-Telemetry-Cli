-- CORZ Database Schema v1.0
-- Reference: Digital Bilal SDD Section 3.2

PRAGMA foreign_keys = ON;

-- 1. Environment Context (Section 3.2.1)
CREATE TABLE IF NOT EXISTS environment (
    environment_id TEXT PRIMARY KEY,
    os TEXT NOT NULL,
    desktop_environment TEXT,
    window_manager TEXT,
    keybind_config_version TEXT,
    browser TEXT,
    editor TEXT,
    other_software TEXT,
    first_seen_at TEXT NOT NULL
);

-- 2. Collection Rules (Section 3.2.10)
CREATE TABLE IF NOT EXISTS collection_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    active_from TEXT NOT NULL,
    active_to TEXT,
    sampling_interval_s INTEGER NOT NULL,
    exclusions TEXT NOT NULL
);

-- 3. Retention Policy (Section 3.2.10)
CREATE TABLE IF NOT EXISTS retention_policy (
    data_category TEXT PRIMARY KEY,
    retention_days INTEGER NOT NULL,
    retained_sample_pct REAL NOT NULL
);

-- 4. Raw Events (Section 3.2.2)
CREATE TABLE IF NOT EXISTS raw_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    environment_id TEXT NOT NULL REFERENCES environment(environment_id),
    application TEXT NOT NULL,
    window_title TEXT,
    workspace TEXT,
    input_summary TEXT,
    screenshot_path TEXT,
    collection_rule_id INTEGER REFERENCES collection_rules(id)
);

CREATE INDEX IF NOT EXISTS idx_raw_events_ts ON raw_events(timestamp);
CREATE INDEX IF NOT EXISTS idx_raw_events_app ON raw_events(application);
CREATE INDEX IF NOT EXISTS idx_raw_events_env ON raw_events(environment_id);

-- 5. Input Shortcuts - Level 2/3 (Section 3.2.3 & 3.5)
CREATE TABLE IF NOT EXISTS input_shortcuts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_event_id INTEGER REFERENCES raw_events(id),
    environment_id TEXT NOT NULL REFERENCES environment(environment_id),
    timestamp TEXT NOT NULL,
    shortcut TEXT NOT NULL,
    inferred_action TEXT,
    confidence REAL
);

CREATE INDEX IF NOT EXISTS idx_shortcuts_ts ON input_shortcuts(timestamp);
CREATE INDEX IF NOT EXISTS idx_shortcuts_env ON input_shortcuts(environment_id);

-- 6. Terminal History (Shell Observer for CLI/CachyOS workflows)
CREATE TABLE IF NOT EXISTS terminal_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    environment_id TEXT NOT NULL REFERENCES environment(environment_id),
    command TEXT NOT NULL,
    cwd TEXT,
    exit_code INTEGER,
    duration_seconds REAL
);

CREATE INDEX IF NOT EXISTS idx_term_ts ON terminal_history(timestamp);

-- 7. Semantic Events (Section 3.2.4)
CREATE TABLE IF NOT EXISTS semantic_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_event_id INTEGER REFERENCES raw_events(id),
    timestamp TEXT NOT NULL,
    activity TEXT NOT NULL,
    action TEXT,
    context TEXT,
    duration_seconds INTEGER
);

CREATE INDEX IF NOT EXISTS idx_semantic_ts ON semantic_events(timestamp);

-- 8. Episodes & Goals (Section 3.2.5)
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    goal TEXT,
    start_ts TEXT NOT NULL,
    end_ts TEXT,
    outcome TEXT,
    environment_id TEXT REFERENCES environment(environment_id)
);

CREATE INDEX IF NOT EXISTS idx_episodes_start ON episodes(start_ts);

CREATE TABLE IF NOT EXISTS episode_events (
    episode_id INTEGER NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    semantic_event_id INTEGER NOT NULL REFERENCES semantic_events(id) ON DELETE CASCADE,
    sequence_no INTEGER NOT NULL,
    PRIMARY KEY (episode_id, semantic_event_id)
);

-- 9. Derived Behavior (Section 3.2.6)
CREATE TABLE IF NOT EXISTS derived_behavior (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id INTEGER REFERENCES episodes(id),
    label TEXT NOT NULL,
    confidence REAL NOT NULL,
    analysis_version TEXT NOT NULL,
    computed_at TEXT NOT NULL
);

-- 10. Conversation & Knowledge Base (Section 3.2.7 & 3.2.8)
CREATE TABLE IF NOT EXISTS conversation_episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    participants TEXT,
    context TEXT,
    topic TEXT,
    transcript TEXT,
    observed_patterns TEXT,
    consent_status TEXT NOT NULL DEFAULT 'anonymized'
);

CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    display_name TEXT NOT NULL,
    relationship TEXT,
    known_topics TEXT,
    interaction_frequency TEXT,
    consent_status TEXT NOT NULL DEFAULT 'anonymized'
);

-- 11. Tool Calls & Permissions (Section 3.2.9)
CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    arguments TEXT NOT NULL,
    result TEXT,
    permission_decision TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS permission_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_call_id INTEGER REFERENCES tool_calls(id),
    rule_matched TEXT NOT NULL,
    decision TEXT NOT NULL,
    timestamp TEXT NOT NULL
);

-- 12. Behavioral Profile (Section 3.2.11)
CREATE TABLE IF NOT EXISTS behavioral_profile (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    situation_features TEXT NOT NULL,
    action_probabilities TEXT NOT NULL,
    model_version TEXT NOT NULL,
    computed_at TEXT NOT NULL
);

-- 13. System Key-Value State
CREATE TABLE IF NOT EXISTS collector_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 14. Browser Activity & Search Extraction
CREATE TABLE IF NOT EXISTS browser_activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_event_id INTEGER REFERENCES raw_events(id),
    timestamp TEXT NOT NULL,
    environment_id TEXT NOT NULL REFERENCES environment(environment_id),
    domain TEXT NOT NULL,
    action_type TEXT NOT NULL, -- 'search', 'watch', 'prompt', 'repo', 'browse'
    query_or_title TEXT NOT NULL,
    url TEXT
);

CREATE INDEX IF NOT EXISTS idx_browser_ts ON browser_activity(timestamp);
CREATE INDEX IF NOT EXISTS idx_browser_domain ON browser_activity(domain);

-- 15. Git Activity & Repository Tracking
CREATE TABLE IF NOT EXISTS git_activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    environment_id TEXT NOT NULL REFERENCES environment(environment_id),
    repo_name TEXT NOT NULL,
    repo_path TEXT NOT NULL,
    branch TEXT NOT NULL,
    commit_hash TEXT,
    commit_message TEXT,
    files_changed INTEGER,
    lines_added INTEGER,
    lines_deleted INTEGER
);

CREATE INDEX IF NOT EXISTS idx_git_ts ON git_activity(timestamp);
CREATE INDEX IF NOT EXISTS idx_git_repo ON git_activity(repo_name);
