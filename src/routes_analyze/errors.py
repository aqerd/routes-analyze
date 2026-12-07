"""Ошибки на границах приложения; сообщения не содержат тела запросов."""


class ApplicationError(Exception):
    """Ошибка, которую можно показать пользователю без traceback."""


class ConfigurationError(ApplicationError):
    pass


class TransportError(ApplicationError):
    pass


class ProviderError(ApplicationError):
    pass


class SchemaError(ApplicationError):
    pass


class SnapshotError(ApplicationError):
    pass


class MissingDataError(SnapshotError):
    pass
