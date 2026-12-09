"""The library's own errors derive from Exception, not BaseException.

They derived from BaseException until 0.7.0, so a caller's
`except Exception:` let them escape and could end an asyncio task.
"""
import inspect

import pytest

from franklinwh_cloud import exceptions
from franklinwh_cloud.exceptions import InvalidOperatingModeOption

ALL = [c for _, c in inspect.getmembers(exceptions, inspect.isclass)
       if issubclass(c, BaseException) and c.__module__ == exceptions.__name__]


@pytest.mark.parametrize("cls", ALL, ids=lambda c: c.__name__)
def test_every_library_error_is_an_exception(cls):
    assert issubclass(cls, Exception)


def test_the_five_former_baseexceptions_are_covered():
    names = {c.__name__ for c in ALL}
    assert {"InvalidOperatingMode", "InvalidOperatingModeOption", "UauthorizedRequest",
            "BadRequestParsingError", "InvalidTOUScheduleOption"} <= names


def test_except_exception_catches_a_refused_mode():
    try:
        raise InvalidOperatingModeOption("Smart Energy Dispatch not enrolled")
    except Exception as e:
        assert "not enrolled" in str(e)


def test_still_catchable_by_name():
    with pytest.raises(InvalidOperatingModeOption):
        raise InvalidOperatingModeOption("x")
