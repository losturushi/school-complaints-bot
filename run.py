import asyncio
import logging

from school_bot.main import main

if __name__ == "__main__":
    # Configure basic logging as part of the run script
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    try:
        logging.info("Starting bot...")
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.warning("Bot stopped automatically.")
    except Exception as e:
        logging.exception("Bot stopped due to an error.")