"""Keyset ("cursor") pagination.

Page-number pagination runs COUNT(*) over every matching row on each request
and reads past all skipped rows to reach page N, so both get slower as the
table grows. A cursor says "continue after id X": every page is one short
index read, however deep and however large the table. The trade is that
there is no total and no jumping to an arbitrary page.
"""

from rest_framework.pagination import CursorPagination


class CaseCursorPagination(CursorPagination):
    ordering = "-id"  # newest first
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


class HistoryCursorPagination(CursorPagination):
    ordering = "-id"  # most recent event first
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200
