"""
counterpart/main.py

Entry point. Run with:
  python -m counterpart.main                    # starts scheduler
  python -m counterpart.main --once             # single run, then exit
  python -m counterpart.main --config path.yaml
"""
import argparse
import logging
import sys
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("counterpart")


def run_once(config_path: str):
    from counterpart.core.config import load_config
    from counterpart.core.ingestion import IngestionEngine

    config = load_config(config_path)
    engine = IngestionEngine(config)
    results = engine.run()

    logger.info("Results:")
    for project_id, count in results.items():
        logger.info("  %-30s %d entries written", project_id, count)


def run_scheduled(config_path: str):
    from apscheduler.schedulers.blocking import BlockingScheduler
    from counterpart.core.config import load_config

    config = load_config(config_path)
    interval = config.schedule_interval_hours

    logger.info("Counterpart starting — ingestion every %d hours", interval)
    logger.info("Projects: %s", [p.id for p in config.projects])

    # Run immediately on startup
    run_once(config_path)

    scheduler = BlockingScheduler()
    scheduler.add_job(
        run_once,
        "interval",
        hours=interval,
        args=[config_path],
        id="ingestion",
    )
    scheduler.start()


def main():
    parser = argparse.ArgumentParser(
        description="Counterpart — self-updating project memory"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run ingestion once and exit",
    )
    parser.add_argument(
        "--config",
        default="counterpart.yaml",
        help="Path to config file (default: counterpart.yaml)",
    )
    args = parser.parse_args()

    if not Path(args.config).exists():
        logger.error(
            "Config file not found: %s\n"
            "Copy counterpart.example.yaml → counterpart.yaml and fill in your credentials.",
            args.config,
        )
        sys.exit(1)

    if args.once:
        run_once(args.config)
    else:
        run_scheduled(args.config)


if __name__ == "__main__":
    main()
