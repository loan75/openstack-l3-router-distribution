import logging
import sys
import typing as ty


def setup_logging(
    name: str,
    handlers: ty.Optional[ty.List[logging.Handler]] = None,
    level: ty.Optional[int] = None,
) -> logging.Logger:
    """Set up logging for a named logger.
    Gets and initializes a named logger, ensuring it at least has a
    `logging.NullHandler` attached.

    Args:
        name (str):Name of the logger.
        handlers (list): A list of `logging.Handler` objects to attach to the logger.
        level (int):Log level to set the logger at.

    Returns:
        logging.Logger: object that can be used to emit log messages.
    """
    handlers = handlers or []
    log = logging.getLogger(name)
    if len(log.handlers) == 0 and not handlers:
        log.addHandler(logging.NullHandler())
    for h in handlers:
        log.addHandler(h)
    if level:
        log.setLevel(level)
    return log


def enable_logging(
    debug: bool = False,
    path: ty.Optional[str] = None,
    stream: ty.Optional[ty.TextIO] = None,
    format_stream: bool = False,
    format_template: str = "%(asctime)s %(levelname)s: %(name)s %(message)s",
    handlers: ty.Optional[ty.List[logging.Handler]] = None,
) -> None:
    """Enable logging output.
    Helper function to enable logging. This function is available for
    debugging purposes and for folks doing simple applications who want an
    easy 'just make it work for me'. For more complex applications or for
    those who want more flexibility, the standard library ``logging`` package
    will receive these messages in any handlers you create.

    Args:
        debug (bool): Set this to ``True`` to receive debug messages.
        path (str): If a *path* is specified, logging output will written to that file
            in addition to sys.stderr.
            The path is passed to logging.FileHandler, which will append messages
            the file (and create it if needed).
        stream: One of ``None `` or ``sys.stdout`` or ``sys.stderr``.
            If it is ``None``, nothing is logged to a stream.
            If it isn't ``None``, console output is logged to this stream.
        format_stream (bool): If format_stream is False, the default, apply ``format_template`` to
            ``path`` but not to ``stream`` outputs. If True, apply
            ``format_template`` to ``stream`` outputs as well.
        format_template (str): Template to pass to :class:`logging.Formatter`.
    """
    if not stream and not path:
        stream = sys.stderr

    if debug:
        level = logging.DEBUG
    else:
        level = logging.INFO

    formatter = logging.Formatter(format_template)

    if handlers:
        for handler in handlers:
            handler.setFormatter(formatter)

    else:
        handlers = []

        if stream is not None:
            console = logging.StreamHandler(stream)
            if format_stream:
                console.setFormatter(formatter)
            handlers.append(console)

        if path is not None:
            file_handler = logging.FileHandler(path)
            file_handler.setFormatter(formatter)
            handlers.append(file_handler)

    setup_logging("router_distribution", handlers=handlers, level=level)
