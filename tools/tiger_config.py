"""Shared HTTP settings for the Tiger quote and account clients."""
from pathlib import Path


HTTP_POOL_SIZE = 8


def new_tiger_config():
    from tigeropen.common.util import web_utils
    from tigeropen.tiger_open_config import TigerOpenClientConfig

    # Tiger 3.9 shares one urllib3 manager across all clients. Allow room for
    # three markets, history, symbol lookup and positions before domain lookup.
    pool = getattr(web_utils, "http_pool", None)
    options = getattr(pool, "connection_pool_kw", None)
    if isinstance(options, dict) and 0 < options.get("maxsize", 1) < HTTP_POOL_SIZE:
        options["maxsize"] = HTTP_POOL_SIZE

    config = TigerOpenClientConfig(props_path=str(Path(__file__).resolve().parent))
    config.timeout = 6
    config.retry_max_tries = 1
    return config
