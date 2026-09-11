from unittest import TestCase, mock

from router_distribution import _log


@mock.patch('router_distribution._log.logging')
class TestLog(TestCase):
    def test_setup_logging(self, logging_mock):
        logger_name = "test"
        handler_mock = mock.MagicMock()
        level_mock = mock.MagicMock()
        logger_mock = mock.MagicMock()
        logging_mock.getLogger.return_value = logger_mock

        result = _log.setup_logging(logger_name, [handler_mock], level_mock)
        logging_mock.getLogger.assert_called_once_with(logger_name)
        logger_mock.addHandler.assert_called_once_with(handler_mock)
        logger_mock.setLevel.assert_called_once_with(level_mock)
        self.assertTrue(result, logger_mock)

    def test_setup_logging_nullhandlers(self, logging_mock):
        logger_name = "test"
        _log.setup_logging(logger_name)
        logging_mock.NullHandler.assert_called_once()

    @mock.patch('router_distribution._log.sys')
    @mock.patch('router_distribution._log.setup_logging')
    def test_enable_logging_default(self, setup_mock, sys_mock, logging_mock):
        logging_mock.INFO

        _log.enable_logging()
        logging_mock.Formatter.assert_called_once_with(
            "%(asctime)s %(levelname)s: %(name)s %(message)s")
        logging_mock.StreamHandler.assert_called_once_with(sys_mock.stderr)

        setup_mock.assert_called_once_with(
            "router_distribution", handlers=[logging_mock.StreamHandler()], level=logging_mock.INFO)

    @mock.patch('router_distribution._log.sys')
    @mock.patch('router_distribution._log.setup_logging')
    def test_enable_logging_with_handlers(self, setup_mock, _, logging_mock):

        debug = True
        format_template = "%(asctime)s"
        handlers = [mock.MagicMock()]

        _log.enable_logging(
            debug=debug, format_template=format_template, handlers=handlers)

        logging_mock.Formatter.assert_called_once_with(format_template)
        handlers[0].setFormatter.assert_called_once_with(
            logging_mock.Formatter())
        setup_mock.assert_called_once_with(
            "router_distribution", handlers=handlers, level=logging_mock.DEBUG)

    @mock.patch('router_distribution._log.sys')
    @mock.patch('router_distribution._log.setup_logging')
    def test_enable_logging_without_handles(self, setup_mock, _, logging_mock):

        debug = True
        path = "/test",
        stream = [mock.MagicMock()]
        format_stream = True
        format_template = "%(asctime)s"

        _log.enable_logging(debug, path, stream,
                            format_stream, format_template)

        logging_mock.Formatter.assert_called_once_with(format_template)
        logging_mock.StreamHandler.assert_called_once_with(stream)
        logging_mock.FileHandler.assert_called_once_with(path)
        setup_mock.assert_called_once_with(
            "router_distribution",
            handlers=[logging_mock.StreamHandler(), logging_mock.FileHandler()],
            level=logging_mock.DEBUG)
