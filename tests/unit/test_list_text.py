"""The one "a, b and c" joiner every Python caller uses."""

from __future__ import annotations

import pytest

from gofer.utils.list_text import and_list


@pytest.mark.parametrize(
    ("items", "text"),
    [
        ([], ""),
        (["Rem"], "Rem"),
        (["Rem", "Pax"], "Rem and Pax"),
        (["Rem", "Pax", "Juno"], "Rem, Pax and Juno"),
        (("Mon", "Wed", "Fri", "Sun"), "Mon, Wed, Fri and Sun"),
    ],
)
def test_items_join_with_commas_and_a_final_and(items: list[str], text: str) -> None:
    assert and_list(items) == text


def test_quoted_items_keep_their_quotes() -> None:
    assert and_list(["“Build”", "“Test, then ship”"]) == "“Build” and “Test, then ship”"
    assert and_list(["“Build”", "“Test”", "“Ship”"]) == "“Build”, “Test” and “Ship”"
