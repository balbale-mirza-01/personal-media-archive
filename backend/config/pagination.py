"""Pagination used by every list endpoint."""
from rest_framework.pagination import PageNumberPagination


class StandardPagination(PageNumberPagination):
    """100 items per page by default; clients may ask for up to 1000 with
    ``?page_size=``. Unordered querysets are ordered by primary key so that
    walking through the pages never skips or repeats an item."""

    page_size = 100
    page_size_query_param = "page_size"
    max_page_size = 1000

    def paginate_queryset(self, queryset, request, view=None):
        if hasattr(queryset, "ordered") and not queryset.ordered:
            queryset = queryset.order_by("pk")
        return super().paginate_queryset(queryset, request, view)
