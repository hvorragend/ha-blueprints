import asyncio
import logging

import pytest

logging.getLogger().setLevel(logging.ERROR)


@pytest.fixture
def expected_lingering_timers() -> bool:
    """Simulated households end with runs parked in a delay: or a for: timer."""
    return True


@pytest.fixture
def expected_lingering_tasks() -> bool:
    return True


@pytest.fixture(autouse=True)
async def enable_event_loop_debug() -> None:
    """Overrides the stock fixture: timing must not pay for asyncio debug mode."""
    asyncio.get_running_loop().set_debug(False)
    logging.getLogger().setLevel(logging.ERROR)
