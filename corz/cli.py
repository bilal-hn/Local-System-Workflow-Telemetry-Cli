"""CORZ Unified CLI: Command line interface for observation, goals, stats, and verification."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from corz.collector.engine import CollectorEngine
from corz.collector.goal_manager import GoalManager
from corz.collector.shell_observer import ShellObserver
from corz.collector.verify import DatasetVerifier
from corz.memory.memory_manager import MemoryManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("corz.cli")


def cmd_run(args: argparse.Namespace) -> None:
    engine = CollectorEngine(config_path=args.config)
    print(f"🚀 Launching CORZ Collector on {engine.environment_id}...")
    print("Press Ctrl+C to stop or run 'corz pause' in another terminal.")
    engine.run()


def cmd_pause(args: argparse.Namespace) -> None:
    engine = CollectorEngine()
    engine.pause()
    print("⏸️  CORZ observation paused.")


def cmd_resume(args: argparse.Namespace) -> None:
    engine = CollectorEngine()
    engine.resume()
    print("▶️  CORZ observation resumed.")


def cmd_toggle(args: argparse.Namespace) -> None:
    engine = CollectorEngine()
    if engine.is_paused:
        engine.resume()
        print("▶️  Resumed CORZ.")
    else:
        engine.pause()
        print("⏸️  Paused CORZ.")


def cmd_status(args: argparse.Namespace) -> None:
    engine = CollectorEngine()
    status = engine.get_status()
    state_str = "⏸️ PAUSED" if status["status"] == "paused" else "🟢 RECORDING"
    print("\n=== CORZ System Status ===")
    print(f"State:            {state_str}")
    print(f"Environment ID:   {status['environment_id']}")
    print(f"Evdev Active:     {status['evdev_active']}")

    active_goal = status.get("active_goal")
    if active_goal:
        print(f"Active Goal:      🎯 \"{active_goal.get('goal')}\"")
        print(f"Goal Started At:  {active_goal.get('start_ts')}")
    else:
        print("Active Goal:      None (Set one with: corz goal \"your task\")")
    print(f"Status file:      {status['status_file']}\n")


def cmd_goal(args: argparse.Namespace) -> None:
    gm = GoalManager()
    memory = MemoryManager()
    env_id = memory.get_state("current_environment_id") or "cachyoslinux_hyprland_v1"

    if not args.text or len(args.text) == 0:
        # Query status
        res = gm.get_status()
        if res["active"]:
            print(f"\n🎯 Active Goal: \"{res['goal']}\"")
            print(f"Episode ID:  #{res['episode_id']}")
            print(f"Elapsed:     {res['elapsed']}")
            print("Run 'corz goal done' when completed.\n")
        else:
            print("\n💡 No active goal. Set one with: corz goal \"finish compiler project\"\n")
        return

    sub = args.text[0].strip().lower()
    if sub in ("done", "finish", "complete"):
        res = gm.complete_goal(outcome="completed")
        if res:
            print(f"\n✅ Marked goal completed: \"{res['goal']}\" (Episode #{res['episode_id']})\n")
        else:
            print("No active goal to finish.")
    elif sub in ("clear", "cancel", "abandon"):
        res = gm.complete_goal(outcome="abandoned")
        if res:
            print(f"\n❌ Cleared goal: \"{res['goal']}\"\n")
        else:
            print("No active goal to clear.")
    else:
        # Setting a new goal
        full_text = " ".join(args.text).strip()
        res = gm.set_goal(goal_text=full_text, environment_id=env_id)
        print(f"\n🎯 Goal set: \"{res['goal']}\" (Episode #{res['episode_id']})")
        print("CORZ will track this session's focus and progress.\n")


def cmd_stats(args: argparse.Namespace) -> None:
    memory = MemoryManager()
    stats = memory.get_stats_summary()

    print("\n=== CORZ Behavioral Data Summary ===")
    print(f"Total Raw Observations:   {stats['total_raw_events']:,}")
    print(f"Browser Searches/Watches: {stats.get('total_browser_activities', 0):,}")
    print(f"Modifier Shortcuts Logged: {stats['total_shortcuts']:,}")
    print(f"Terminal Commands:        {stats['total_terminal_commands']:,}")
    print(f"Git Repo Snapshots:       {stats.get('total_git_activities', 0):,}")
    print(f"Total Episodes Tracked:   {stats['total_episodes']}")
    print(f"Database Path:            {stats['db_path']}")
    size_mb = stats['db_size_bytes'] / (1024 * 1024)
    print(f"Database Size:            {size_mb:.2f} MB")

    if stats["first_recorded"] and stats["last_recorded"]:
        print(f"First Observation:        {stats['first_recorded']}")
        print(f"Latest Observation:       {stats['last_recorded']}")

    if stats["top_applications"]:
        print("\nTop Observed Applications:")
        for app in stats["top_applications"]:
            print(f"  • {app['application']:<20} {app['app_count']:>5} events")
    print()


def cmd_verify(args: argparse.Namespace) -> None:
    verifier = DatasetVerifier()
    res = verifier.run_full_verification()

    print("\n=== CORZ Dataset Training Readiness Verification ===")
    print(f"Overall Quality Score:    {res.get('overall_score', 0)} / 100")
    print(f"Readiness Status:         {res.get('readiness')}")
    print(f"Privacy Hygiene:          {'PASSED ✅ (0 leaks)' if res.get('privacy_hygiene_passed') else 'FAILED ⚠️'}")
    print(f"Environment Tagging:      {'COMPLETE ✅' if res.get('environment_tagging_complete') else 'INCOMPLETE ⚠️'}")
    print(f"Title Richness:           {res.get('title_richness_pct', 0)}% descriptive")
    print(f"Unique Apps Observed:     {res.get('unique_apps_observed', 0)}")
    if res.get('app_list'):
        print(f"Observed Apps:            {', '.join(res['app_list'])}")
    print(f"Timeline Gaps (>15m):     {res.get('large_timeline_gaps', 0)}")
    print()


def cmd_record_cmd(args: argparse.Namespace) -> None:
    so = ShellObserver()
    dur_ms = float(args.duration) if args.duration else None
    so.record(
        command=args.cmd,
        cwd=args.pwd or os.getcwd(),
        exit_code=int(args.status or 0),
        duration_ms=dur_ms,
    )


def cmd_setup_fish(args: argparse.Namespace) -> None:
    so = ShellObserver()
    target = so.install_fish_hook()
    print(f"✅ Installed CORZ Fish shell hook to: {target}")
    print("Now all terminal commands in Fish will be safely recorded into terminal_history.")


def cmd_setup_service(args: argparse.Namespace) -> None:
    service_dir = Path.home() / ".config" / "systemd" / "user"
    service_dir.mkdir(parents=True, exist_ok=True)
    unit_file = service_dir / "corz-collector.service"

    corz_bin = Path(sys.executable).parent / "corz"
    if not corz_bin.exists():
        corz_bin = Path.home() / ".local" / "bin" / "corz"

    content = f"""[Unit]
Description=CORZ Behavioral Data Collector Daemon
After=graphical-session.target

[Service]
Type=simple
ExecStart={corz_bin} run
Restart=on-failure
RestartSec=5
Environment=PATH={os.environ.get('PATH', '/usr/bin:/bin')}

[Install]
WantedBy=default.target
"""
    unit_file.write_text(content, encoding="utf-8")
    print(f"✅ Created systemd service unit: {unit_file}")
    print("To enable auto-start at login, run:")
    print("  systemctl --user daemon-reload")
    print("  systemctl --user enable --now corz-collector.service")


CYAN = "\033[38;5;51m"
BLUE = "\033[38;5;39m"
PURPLE = "\033[38;5;141m"
GREEN = "\033[38;5;48m"
YELLOW = "\033[38;5;220m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"

BANNER = f"""
{CYAN}  ██████╗ {BLUE}██████╗ {PURPLE}██████╗ {CYAN}███████╗
{CYAN} ██╔════╝{BLUE}██╔═══██╗{PURPLE}██╔══██╗{CYAN}╚══███╔╝
{CYAN} ██║     {BLUE}██║   ██║{PURPLE}██████╔╝{CYAN}  ███╔╝ 
{CYAN} ██║     {BLUE}██║   ██║{PURPLE}██╔══██╗{CYAN} ███╔╝  
{CYAN} ╚██████╗{BLUE}╚██████╔╝{PURPLE}██║  ██║{CYAN}███████╗
{CYAN}  ╚═════╝{BLUE} ╚═════╝ {PURPLE}╚═╝  ╚═╝{CYAN}╚══════╝{RESET}
 {BOLD}CHRONICALLY ONLINE REPLICATED ZYGOTE{RESET}
 {DIM}Personal Behavioral Agent • CachyOS Edition • v0.1.0{RESET}
"""


def cmd_help(args: Optional[argparse.Namespace] = None) -> None:
    print(BANNER)
    print(f"""{CYAN}╭───────────────────────────────────────────────────────────────────╮{RESET}
{CYAN}│{RESET}  {BOLD}CORE DAEMON & BACKGROUND SERVICE{RESET}                                 {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz run{RESET}              Start collector in current terminal      {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz setup-service{RESET}    Install systemd auto-start login service {CYAN}│{RESET}
{CYAN}├───────────────────────────────────────────────────────────────────┤{RESET}
{CYAN}│{RESET}  {BOLD}GOALS & EPISODE SPRINT TRACKING{RESET}                                  {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz goal "<task>"{RESET}    Start tracking a focused work sprint     {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz goal{RESET}             Check active goal, elapsed focus & status{CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz goal done{RESET}        Mark active goal successfully completed  {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz goal clear{RESET}       Abandon or cancel active goal            {CYAN}│{RESET}
{CYAN}├───────────────────────────────────────────────────────────────────┤{RESET}
{CYAN}│{RESET}  {BOLD}PRIVACY & PAUSE CONTROLS{RESET}                                         {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz pause{RESET}            Freeze observation & screenshots         {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz resume{RESET}           Resume observation                       {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz toggle{RESET}           Toggle pause/resume (bind to Hyprland)   {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz status{RESET}           View current state, environment, & goal  {CYAN}│{RESET}
{CYAN}├───────────────────────────────────────────────────────────────────┤{RESET}
{CYAN}│{RESET}  {BOLD}METRICS & TRAINING READINESS{RESET}                                     {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz stats{RESET}            Summary of events, apps, & DB footprint  {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz verify{RESET}           Run the 5 ML quality & leak check tests  {CYAN}│{RESET}
{CYAN}├───────────────────────────────────────────────────────────────────┤{RESET}
{CYAN}│{RESET}  {BOLD}INTEGRATIONS{RESET}                                                     {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz install-fish-hook{RESET} Install terminal history hook for Fish   {CYAN}│{RESET}
{CYAN}│{RESET}    {GREEN}corz help{RESET}             Display this command cheatsheet          {CYAN}│{RESET}
{CYAN}╰───────────────────────────────────────────────────────────────────╯{RESET}

 {DIM}📁 SQLite Storage:{RESET}  ~/.local/share/corz/corz.db
 {DIM}📸 Screenshots:{RESET}     ~/.local/share/corz/screenshots/
""")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="corz",
        description="CORZ: Chronically Online Replicated Zygote - Behavioral Collector & AI Companion",
    )
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # help
    subparsers.add_parser("help", help="Show full command cheatsheet & functionality reference")

    # run
    p_run = subparsers.add_parser("run", help="Run the collector engine in foreground/daemon")
    p_run.add_argument("--config", "-c", type=str, help="Path to custom config.yaml")

    # pause / resume / toggle / status
    subparsers.add_parser("pause", help="Pause data collection")
    subparsers.add_parser("resume", help="Resume data collection")
    subparsers.add_parser("toggle", help="Toggle pause/resume (for keybindings)")
    subparsers.add_parser("status", help="Show current collector status")

    # goal
    p_goal = subparsers.add_parser("goal", help="Manage current session goal and episode")
    p_goal.add_argument("text", nargs="*", help="Goal description or 'done' / 'clear'")

    # stats & verify
    subparsers.add_parser("stats", help="Show recorded data statistics")
    subparsers.add_parser("verify", help="Verify training utility and privacy hygiene")

    # fish integration
    subparsers.add_parser("install-fish-hook", help="Install Fish shell history recorder hook")
    subparsers.add_parser("setup-service", help="Install systemd user service for auto-start")

    # internal cmd record
    p_rc = subparsers.add_parser("record-cmd", help=argparse.SUPPRESS)
    p_rc.add_argument("--cmd", required=True)
    p_rc.add_argument("--status", default="0")
    p_rc.add_argument("--duration", default=None)
    p_rc.add_argument("--pwd", default=None)

    args = parser.parse_args()

    if not args.command:
        cmd_help()
        sys.exit(0)

    dispatch = {
        "help": cmd_help,
        "run": cmd_run,
        "pause": cmd_pause,
        "resume": cmd_resume,
        "toggle": cmd_toggle,
        "status": cmd_status,
        "goal": cmd_goal,
        "stats": cmd_stats,
        "verify": cmd_verify,
        "record-cmd": cmd_record_cmd,
        "install-fish-hook": cmd_setup_fish,
        "setup-service": cmd_setup_service,
    }

    fn = dispatch.get(args.command)
    if fn:
        fn(args)
    else:
        cmd_help()


if __name__ == "__main__":
    main()
