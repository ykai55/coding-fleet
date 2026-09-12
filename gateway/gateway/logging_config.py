import logging


class SuppressWebSocketHandshake(logging.Filter):
    """Uvicorn logs WS request targets to uvicorn.error, not uvicorn.access."""

    def filter(self, record):
        return not (record.levelno < logging.WARNING and '"WebSocket ' in record.getMessage())


def install_logging_filters():
    logger = logging.getLogger("uvicorn.error")
    if not any(isinstance(item, SuppressWebSocketHandshake) for item in logger.filters):
        logger.addFilter(SuppressWebSocketHandshake())
