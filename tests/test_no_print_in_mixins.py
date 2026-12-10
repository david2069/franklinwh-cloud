"""DEF-TOU-STRAY-PRINTS: library mixins never write to stdout (it corrupts
``--json`` output and bypasses log levels). Offline (AP-13).
"""
import ast
import logging
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

import franklinwh_cloud.mixins as mixins_pkg
from franklinwh_cloud.mixins.tou import TouMixin

MIXINS = Path(mixins_pkg.__file__).parent


def test_no_print_calls_in_mixins():
    """AST, so a print() in a docstring example doesn't count."""
    found = []
    for f in sorted(MIXINS.glob("*.py")):
        for node in ast.walk(ast.parse(f.read_text())):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "print"):
                found.append(f"{f.name}:{node.lineno}")
    assert found == []


@pytest.mark.asyncio
async def test_tou_list_error_is_logged_not_printed(capsys, caplog):
    c = MagicMock()
    c.url_base = "https://example.invalid/"
    c.gateway = "99900000000000009999"
    c._post = AsyncMock(return_value={"code": 500, "message": "boom", "result": None})
    with caplog.at_level(logging.WARNING, logger="franklinwh_cloud"):
        await TouMixin.get_gateway_tou_list(c)
    assert capsys.readouterr().out == ""
    assert "code 500 - boom" in caplog.text
