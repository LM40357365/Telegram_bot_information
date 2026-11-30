"""Entry point: ``python -m hlbot``."""

from __future__ import annotations

import logging
import sys

from .config import Config, ConfigError


def main() -> int:
    try:
        config = Config.from_env()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    logging.basicConfig(
        level=config.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logs every Telegram poll at INFO, which would include the bot token in URLs
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("websockets").setLevel(logging.WARNING)

    from .bot import HyperliquidBot

    HyperliquidBot(config).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
