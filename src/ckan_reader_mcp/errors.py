"""What can go wrong with a call, worded for the model that made it.

Every message is this server's own. It says what was wrong, which argument to
change and what to call instead. It never repeats text from a portal, because
such text would then read as the server speaking, nor the value of an
argument, because messages can end up in logs.
"""

import math


class ReaderError(Exception):
    """A call that cannot be answered. Its text is what the model is told."""


class ArgumentError(ReaderError):
    """An argument that cannot be used as it stands."""

    def __init__(self, argument: str, problem: str) -> None:
        super().__init__(f"{argument}: {problem}")
        self.argument = argument


class UnknownDatasetError(ArgumentError):
    """The portal has no dataset with this ID."""

    def __init__(self) -> None:
        super().__init__(
            "dataset_id",
            "the portal has no dataset with this ID. Call search_datasets and use a dataset_id "
            "from its results.",
        )


class UnknownTableError(ArgumentError):
    """The portal has no table with this ID that rows can be read from."""

    def __init__(self) -> None:
        super().__init__(
            "table_id",
            "the portal has no queryable table with this ID. Call get_dataset and use a table_id "
            "from its tables.",
        )


class TableTooLargeError(ReaderError):
    """More rows would have to be read than one call may read."""

    def __init__(self, rows: int, limit: int) -> None:
        super().__init__(
            f"This covers {rows:,} rows and one call reads at most {limit:,}, so nothing was "
            "calculated. Add filters that select fewer rows. For the highest or lowest value of a "
            "number or date column, query_table with sort_by works on a table of any size."
        )


class PortalError(ReaderError):
    """The portal could not be asked, or its answer cannot be used."""


class PortalTimeoutError(PortalError):
    """The portal took too long."""

    def __init__(self) -> None:
        super().__init__(
            "The portal did not answer in time. Try once more; if it fails again, ask for less, "
            "with fewer rows or more filters."
        )


class PortalBusyError(PortalError):
    """The portal limits how often it is asked."""

    def __init__(self, seconds: float = 0) -> None:
        wait = f"at least {math.ceil(seconds)} seconds" if seconds else "a minute"
        super().__init__(
            f"The portal is receiving too many requests. Wait {wait} before trying again."
        )


class PortalUnavailableError(PortalError):
    """The portal could not be reached, or failed."""

    def __init__(self) -> None:
        super().__init__(
            "The portal cannot be reached or is not working at the moment. Try again later."
        )


class PortalRefusalError(PortalError):
    """The portal refused a request this server took for a valid one."""

    def __init__(self) -> None:
        super().__init__(
            "The portal refused this request. If the call has optional arguments such as search, "
            "sort_by or filters, try it with fewer of them."
        )


class RequestTooLongError(PortalError):
    """The request would be longer than an address can be, so it was not sent."""

    def __init__(self) -> None:
        super().__init__(
            "This request is too long to be sent. Name fewer columns, or use fewer or shorter "
            "filters."
        )


class AnswerTooLargeError(PortalError):
    """The portal sent more than this server reads."""

    def __init__(self) -> None:
        super().__init__(
            "The portal's answer is larger than this server reads. Select less, where the call "
            "allows it: with filters, a smaller limit or fewer columns."
        )


class ResultTooLargeError(PortalError):
    """Not even the smallest useful part of an answer fits into one result."""

    def __init__(self) -> None:
        super().__init__(
            "What the portal holds here is too long for one result. If the call names columns, "
            "name fewer or other ones."
        )


class UnexpectedAnswerError(PortalError):
    """The portal's answer does not have the form this server reads."""

    def __init__(self) -> None:
        super().__init__(
            "The portal sent an answer this server cannot read. Trying again with the same "
            "arguments is unlikely to help."
        )


class ForbiddenAddressError(PortalError):
    """The request would have gone somewhere this server does not go."""

    def __init__(self) -> None:
        super().__init__(
            "The portal pointed to an address this server is not allowed to contact, so nothing "
            "was read."
        )


class TableChangedError(PortalError):
    """A table's rows changed between two pages of one calculation."""

    def __init__(self) -> None:
        super().__init__(
            "The table was updated while it was being read, so nothing was calculated. Call again."
        )
